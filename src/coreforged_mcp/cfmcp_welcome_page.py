"""The CoreForged menu's page: a one-time site on 127.0.0.1 where a buyer adds a product with the shard from an email.

The buyer pastes the shard (and, the first time, the email they bought with), watches the steps finish, and sees their
products and the email on file. What a claim does (checking the shard, downloading, installing and decrypting the
product) is a pipeline the caller passes in, and so are the products list and the email on file's status and update.
This module serves the page, keeps its state, runs the pipeline in a thread and shows what the pipeline reports. It
never decides whether an email is needed, and it makes no network call of its own. The pipeline reports through Steps,
whose stopped property tells it when the page has given up on its try, so it can stop before it changes anything more.

The server:
- binds 127.0.0.1 only, on a port the OS picks, behind a random 32-byte token in the path: the page's address, which works
  once. The browser's first visit spends it, is given a cookie (HttpOnly, SameSite=Lax, scoped to PAGE_PATH, no longer than
  the page lives) and is sent on to PAGE_PATH, which holds no token. Every request under PAGE_PATH carries the cookie, a read as
  well as a press: one without it, or with a wrong one, answers 403 and changes nothing. A second visit with the spent
  address, or to the page with no cookie, gets a short page that says to open the menu again (SPENT_ADDRESS). A browser
  launched, the first time too, is given an address of its own, which no reply holds. When no browser took the launch and the reply's
  address is spent, or the last launch's address is still unspent after OPENING_S (it never arrived) while no tab is
  open, the reply carries an unspent one, the buyer's way back in. The addresses replies hold die when the browser first
  arrives by one made for a launch. Each spend mints a new cookie value, and
  the old one stops working. A new page gets a new
  token, a new port and a new cookie. A request whose path starts with "//" answers 404: a browser reads //<token>/... as an
  address on another host, so the page is never served there.
- answers 403 to any request whose Host isn't 127.0.0.1:<port>, which stops DNS rebinding, and to any POST whose
  Origin isn't the page's own, a POST with no Origin included, which stops forged forms. It sends no CORS header.
- sends the same security headers on every answer, errors included: a Content-Security-Policy that lets the page load
  only its own files, no caching, no sniffing, no referrer and no framing.
- stops when its time is up, a grace period after a claim finishes or the tries run out (so the page can show the
  outcome), or when the gateway stops it.

A page given the dock_product and undock_product hooks (the gateway's) also docks and undocks products: the list gives
each product the buyer owns and has installed a Dock or an Undock button, and POST /menu/dock and /menu/undock
run the hook with {"name": <the product's plugin name>} and nothing else. Each takes the gates a claim takes, runs
alone, never beside a claim or an email update (409), never takes a try, and answers {"name", "docked", "code",
"restart_needed"}: codes, never a path or an exception's text. Which product may dock is the hook's to say. A page
without the hooks (the command line's) shows no button, and both routes answer the code no_session.

A page given the standing_yes hook (the gateway's and the command line's) shows the user's standing yes, the yes that
lets Claude dock a product with no question (bullet 14b): for each product the hook names, whether it is on and, when
it is, since when and how it was given. The hook is asked each time GET /products answers, so a yes written straight
into its file shows too. A page also given the switch_standing_yes hook (the gateway's alone) gives each of them a
switch, and POST /menu/standing runs that hook with {"name": <the product's plugin name>, "on": <true or false>} and
nothing else, behind the gates Dock takes, alone as Dock runs, and answers {"name", "on", "since", "by", "code"}: codes,
never a path or an exception's text. Which product may switch is the hook's to say. Without that hook the route
answers the code no_session and the list shows each yes as it stands, read-only, with a line saying where the switch is.

The shard and the email travel only in a POST body from the browser to this server. Nothing here logs, returns or
echoes either of them, the token or the page's address: the request log is silenced, an error answers with a short
code, and only open_page and current_page hand the address to the caller, who gives it to the buyer. The email comes
back to the page only in the masked form the hooks give. The page's HTML names its own path, because a page served at
/menu can't reach /menu/app.js by a relative link; that HTML goes only to a request that carries the cookie.

The page opens in the buyer's browser through webbrowser, and no child process that launch starts (xdg-open, a browser,
osascript) gets the gateway's stdin, stdout or stderr, which carry its MCP stream: each comes from DEVNULL unless the
launch pipes it to the child itself, as osascript's script, and on POSIX the child has a session of its own.

A page opens in the browser once. The page's script asks for its status every HEARTBEAT_S
seconds while no claim runs (every second while one does), and each of those asks carries the TAB_HEADER, which says it
is a tab's own. Such an ask is the server's word that a tab has the page open, and nothing else is: neither another
request with the cookie nor a request without it. An open_page while a tab has asked within TAB_OPEN_S opens no browser.
It says REFRESHED, and the tab's next ask is answered with "reload": true, once: the tab reloads, or, where a reload
would lose what the buyer has on it, lists its products afresh. A launch the browser took counts as a tab opening for
OPENING_S, until the tab first asks, so a burst of opens gives one window, and each open after the first says OPENING.
An open after the tab has been quiet past TAB_OPEN_S, and any open of a new page, opens the browser again. The signal
travels only in the /status answer, behind the cookie, and no route is added for it.

A tab the browser has put in the background asks with the TAB_HEADER value "hidden" (TAB_HIDDEN). The server notes that ask
nowhere, so a page whose only tab nobody can see isn't counted as open, and the next open_page launches a window the buyer
can see. That window's first visit takes a new cookie, which retires the hidden tab's. open_page(fresh=True) does the same
on purpose: it retires a live page, whatever its tabs, unless a claim is running on it. A finished page never counts as a tab.

A finished page stays where the buyer is: POST /menu/again, from the Add another product button, takes a page in done back to
ready, with its deadline restored to what its lifetime allows (never less than the grace), so one visit can take several
codes. A page whose installed products aren't all claimed keeps its lifetime after a claim finishes, instead of closing
after the grace. Each finished claim is in /status: the product's name, whether it was claimed already, whether the code was
for another product than the one waited for, and whether it docked. The products still waiting are in /products. What is
claimed comes from the claimed_products hook, else from the standing yes's list; with neither, nothing is known to wait.

The menu is the bundle's front door, and its one list of products. For a page that knows what is claimed, /products lists
each product in hand as {"key", "name", "mark", "state", "progress"}, with the product's look from cfmcp_product_identity:
state is installed, claimed, waiting_restart or ready. The page folds each into the row of the product it names, beside the
version, the status, Dock and Undock and the standing yes, and no row shows a colour's name beside its mark. A product that docks while the gateway runs is noted for the process (note_brought_in,
which the gateway's docks call too), and "restart" in /products says what one restart is for: every product waiting for it,
named once, or, when the client acted on the gateway's notice (note_client_listed), that nothing needs restarting.
A start docks the KeyRing and each product that is claimed, installed here and switched on, so the same restart brings in
every such product this process hasn't docked: the standing yes's list says which are on, and the products list which are
installed and not docked. They are named with the products docked here, and a product that is on but is waiting
for nothing else is shown as waiting_restart.
POST /menu/progress opens a product's ~/.coreforged/<plugin>/progress.html in the buyer's browser, and nothing else.

A gate's answer to a way that spends, publishes, sends, deletes or uses a key, or that declares nothing, is taken on the page
only while the cookie in force was given to a visit by an address the gateway launched in the buyer's own browser and no reply
ever held (owner_screen, noted where an address is spent, from what the page itself made). On any other the route answers with
ANSWERED_ELSEWHERE_DRAFT and records nothing, and the question goes to the AI app's own form or the terminal.

A page given the add_key hook shows an Add a key form, usable only on the page the gateway opened in the owner's own browser
(owner_screen, which the status says as key_here): on any other the route stores nothing and answers add_elsewhere. POST /menu/key takes {"name", "service", "grant", "value"} and nothing
else, behind the gates a claim takes, and runs the hook with a KeyRequest, whose repr shows none of its fields. The key goes
from the browser to this server in that body and from here to the hook, and nowhere else: it is never logged, and never in an
answer, an address or a header. The answer is {"name", "added", "code", "restart_needed"}, and "said" (the hook's lines for the owner's screen, with the key taken out of them) and "can_replace" when the hook gave them; the body may also hold "replace_name", the name of a key already on the ring typed back.

A page the gateway opened in the owner's own browser (owner_screen) also offers to install a kit and to import seeds (cfmcp_menu_extras): POST /menu/extras/count
takes a chosen file as {"kind", "name", "data" (base64), "product", "property"} and answers what it would do, /extras/confirm acts on exactly that file by its id and
SHA-256, and /extras/cancel drops the count. Only the owner's own page takes any of them: on any other the answer is ANSWERED_ELSEWHERE_DRAFT, and the body is
neither parsed nor written, and no larger than MAX_BODY. GET /status carries the controls and the counts waiting ("extras") on that page alone.

Every sentence the buyer reads is in WORDS, whose wording is fixed. LIFETIME_S, TRIES, GRACE_S,
HEARTBEAT_S, TAB_OPEN_S and OPENING_S are draft figures for the security review.
"""
from __future__ import annotations

import contextlib
import functools
import hmac
import html
import http.server
import json
import logging
import os
import re
import secrets
import socket
import socketserver
import subprocess
import threading
import time
import unicodedata
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from coreforged_mcp import cfmcp_menu_extras as menu_extras
from coreforged_mcp import cfmcp_product_identity as product_identity

log = logging.getLogger("coreforged.welcome_page")

LOOPBACK = "127.0.0.1"
LIFETIME_S = 900  # seconds a page lives
TRIES = 5  # wrong shards, unknown shards and mismatched emails a page takes before it refuses more claims
GRACE_S = 120  # seconds a page stays up after a claim finishes or the tries run out, so it can show the outcome
HEARTBEAT_S = 3  # seconds between a tab's asks for its status while no claim runs: app.js's HEARTBEAT_MS
TAB_OPEN_S = 10  # a tab that asked this many seconds ago or less has the page open: three heartbeats and a second
OPENING_S = 30  # seconds a launch the browser took counts as a tab opening, until the tab first asks
MAX_BODY = 4096  # bytes in a POST body
PAGE_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "welcome_page")
TAB_HEADER = "CoreForged-Tab"  # with the value "1", on each of the page's own asks for its status
TAB_HIDDEN = "hidden"  # TAB_HEADER's value from a tab the browser has put in the background: it is not a page anyone can see
# What browser_opened says for an open that leaves the browser alone, because the page is open in it already.
REFRESHED = "not opened again: the menu was already open, and it has been refreshed"
OPENING = "not opened again: the menu is already opening in the browser"
PAGE_PATH = "/menu"  # where the page lives once its address is spent: the address is only a key to it, and works once
_PAGE_SEGMENT = PAGE_PATH.strip("/")
MAX_ADDRESSES = 16  # the addresses one page remembers: its own, and those it made for a browser it launched again

_DRAIN_CAP = 65536  # a refused POST's body is read up to this, so closing the connection doesn't reset the answer
_CONNECTION_TIMEOUT = 10  # seconds a connection may sit without sending
_SERVE_POLL_S = 0.2  # how soon the server notices it has been told to stop
_clock = time.monotonic  # the page's limits run on this clock; the tests move it

# --- What the buyer reads. The wording is fixed. ---------------------------------------------------------------------
# confirm_in_terminal, run_in_terminal, waiting_for_terminal, terminal_wait_over and standing_on_terminal are
# fixed too.
# Changed from the 2026-10-19 wording, and drafts. They say "your AI assistant", where
# the client isn't the point, and the notice no longer says whether to restart: the bundle's restart line is the one place
# the menu says that, so it can't say there is nothing to restart while one is needed.
DONE_DRAFT = "You're all set. Go back to your AI assistant and say: Start my {product} setup."
DONE_NO_PRODUCT_DRAFT = "You're all set. Go back to your AI assistant to carry on."
DOCKS_WHEN_NEEDED_DRAFT = "Your product is installed. Your AI assistant docks it when a task needs it."
WORDS: dict[str, str] = {
    # One per state, carried in /status's "message". The sending and running states have none: the steps show.
    "ready": "Welcome to CoreForged. Paste your Activation code from your email below. It stays on this computer.",
    "wrong_shard": ("That doesn't look like your Activation code. It's 64 letters and numbers, in your CoreForged email. "
                    "Please try again."),
    "not_found": "Activation code not found. Check your activation email for the correct Activation code.",
    "revoked": "This Activation code has been revoked. Contact corporate@coreforged.com.",
    "download_limit": ("This product has reached its download limit. Write to corporate@coreforged.com, and we'll "
                       "sort it out."),
    "network_error": "CoreForged couldn't reach the internet just now. Check your connection and try again.",
    "server_error": "CoreForged couldn't send your product just now. Please try again in a few minutes.",
    # A downloaded package the release key didn't sign as it stands. The page shows the refusal the claim gives
    # (cfmcp_kit_signature.menu_refusal: the product, what failed and the one command that gets the signed copy); these
    # words stand in only for a refusal that came without one.
    "kit_refused": ("CoreForged refused the package it downloaded, so nothing was installed. Get the signed copy from "
                    "your CoreForged menu: run coreforged-mcp menu and add the product there with the Activation code from "
                    "your purchase email."),
    "email_needed": "Please add the email you bought with, then send again.",
    "wrong_email": "That doesn't look like an email address. Please check it and try again.",
    "email_check": ("That email doesn't look like the one on your license ({masked}). Check it and send again. If "
                    "it's right, send it as it is."),
    "email_mismatch": "Your Activation code and that email don't match. Enter the email you bought with, then send again.",
    "expired": "This page has expired. Go back to Claude and say: Open my CoreForged menu.",
    "too_many_tries": ("That's too many tries for one page. Go back to Claude and ask it to open your CoreForged "
                       "menu again."),
    "done": DONE_DRAFT,
    "done_no_product": DONE_NO_PRODUCT_DRAFT,
    # Shown under the message, as notices, without ending the try.
    "restart": DOCKS_WHEN_NEEDED_DRAFT,
    # What a claim did about the copy of the product already installed (the pipeline's _keep_held and _name_the_replaced). Each notice
    # carries the fills named here: the product, the versions and the signed record's fingerprint, as the claim log gives them.
    "kit_kept": ("Your signed {product} {version} (record {record}) was kept, and nothing was installed over it, because "
                 "the {offered} your account holds isn't shown to be newer."),
    "kit_replaced": ("CoreForged replaced your {product} {old} ({record}) with {offered}, the copy your account "
                     "holds."),
    "email_not_saved": "This computer couldn't keep your email safely, so CoreForged will ask for it each time.",
    # The email row and the email on file.
    "email_label": "The email you bought with",
    "email_hint": "CoreForged keeps it on this computer, encrypted, so you only enter it once.",
    "email_on_file": "Email on file: {masked}",
    "no_email_on_file": "No email on file yet. You'll add it with your first Activation code.",
    "update_email": "Update email on file",
    "email_saved": "Saved. Email on file: {masked}",
    # The page's title, headings, labels and buttons, and what it says when its own server stops answering.
    "title": "CoreForged",
    "add_product": "Add a product",
    "shard_label": "The Activation code from your email",
    "send": "Send",
    "closes_at": "This page closes at {time}.",
    "page_gone": "This page has stopped answering. Go back to Claude and say: Open my CoreForged menu.",
    "no_products": "No products yet.",
    # How the products list says each product stands, by the status the gateway gives it. The CLI's list says
    # installed, since nothing docks there. Both lists name every product in the catalog, and say not_installed for one
    # with no copy on this computer. A status not named here shows as it is.
    "product_docked": "Ready",
    "product_installed": "Installed",
    "product_available": "Not in use",
    "product_failed": "Couldn't start",
    "product_license_failed": "License not confirmed",
    "product_blocked": "Not ready yet",
    "product_not_installed": "Not installed",
    # The email section's heading and its form's button.
    "your_email": "Your email",
    "save_email": "Save",
    # The steps, and how each one stands.
    "step_identity": "Identity verified",
    "step_download": "Product downloaded and installed",
    "step_guides": "Guides unlocked",
    "step_tools": "Tools ready",
    "step_next": "What to do next",
    "status_pending": "waiting",
    "status_running": "working on it",
    "status_done": "done",
    "status_failed": "stopped here",
    "status_skipped": "not needed",
    # What the gateway's tool gives the agent to tell the buyer when it opens the page; {url} is the page's address.
    "agent_line": ("Your CoreForged menu is open in your browser. To add a product, paste the Activation code from your email "
                   "there. If you don't see the page, open this address: {url}"),
    "agent_line_email": ("Your CoreForged menu is open in your browser, at your email on file. If you don't see the "
                         "page, open this address: {url}"),
    # The same, when the menu was already open in a tab, which was refreshed instead of a new window opening.
    "agent_line_refreshed": ("Your CoreForged menu was already open in your browser, so CoreForged refreshed it there "
                             "instead of opening another window. If you don't see it, open this address: {url}"),
    "agent_line_email_refreshed": ("Your CoreForged menu was already open in your browser, so CoreForged refreshed it "
                                   "there instead of opening another window. Your email on file is under Your "
                                   "email. If you don't see the page, open this address: {url}"),
    # Notes the pipeline puts beside a step that didn't go to plan, when the claim goes on all the same.
    "guides_failed": ("Something went wrong decoding your guide. Your product is installed but the steps to follow "
                      "to make your product as useful as possible are encoded and something about decoding them "
                      "hasn't completed. Add the Activation code that came in your email when you purchased this "
                      "kit above to try once more. If that fails, a fall back is to reinstall the kit again in a "
                      "terminal. If that fails to unlock the instructions contact corporate@coreforged.com."),
    "guides_locked": ("Something went wrong decoding your guide. Your product is installed but the steps to follow "
                      "to make your product as useful as possible are encoded and something about decoding them "
                      "hasn't completed. Add the Activation code that came in your email when you purchased this "
                      "kit above to try once more. If that fails, a fall back is to reinstall the kit again in a "
                      "terminal. If that fails to unlock the instructions contact corporate@coreforged.com."),
    # What the menu says of the guides in the folder the buyer unzipped the kit into: one notice for each cause, each with
    # its count {n} (the pipeline's _kit_folder_notices; the command line tells the same causes).
    "guides_sealed": ("{n} guide(s) in the folder you unzipped the kit into are still locked. Install the kit "
                      "again. If they stay locked, write to corporate@coreforged.com."),
    "guides_other_code": ("{n} guide(s) in the folder you unzipped the kit into were locked with a different "
                          "Activation code than the one on this computer, so CoreForged left them alone. In your "
                          "CoreForged menu, add the Activation code that came with this kit. It replaces the one "
                          "on this computer. If they stay locked, install the kit again."),
    "guides_changed": ("{n} guide(s) in the folder you unzipped the kit into aren't the original guides for this "
                       "kit, so CoreForged left them as they were. To get fresh ones, unzip the kit again into "
                       "that same folder and replace the files when asked. That undoes any changes you made to "
                       "them. If your computer won't replace them, copy the kit's zip into a new folder of its own "
                       "and unzip it there instead. Then install the kit again, using the zip you just unzipped. "
                       "If it happens again, write to corporate@coreforged.com."),
    "guides_unreadable": ("CoreForged can't read {n} guide(s) in the folder you unzipped the kit into, so no "
                          "action could be taken. They may be damaged. To get fresh ones, unzip the kit again into "
                          "that same folder and replace the files when asked. That undoes any changes you made to "
                          "them. If your computer won't replace them, copy the kit's zip into a new folder of its "
                          "own and unzip it there instead. Then install the kit again, using the zip you just "
                          "unzipped. If it happens again, write corporate@coreforged.com."),
    "guides_write_refused": ("CoreForged couldn't unlock {n} guide(s), because it couldn't save to the folder you "
                             "unzipped the kit into. Close any program that has a guide open. Check that the "
                             "folder isn't read-only and that antivirus isn't blocking it. Then install the kit "
                             "again."),
    "guides_cut_short": ("CoreForged couldn't find the folder you unzipped the kit into, because there are too "
                         "many folders beside the kit's zip. Put the zip in a folder of its own and unzip the kit "
                         "there. Then install the kit again, using the zip in its new place."),
    "guides_network": ("The folder you unzipped the kit into is on a network drive, and CoreForged unlocks guides "
                       "only in a folder on this computer. Copy the kit's zip to this computer and unzip it there. "
                       "Then install the kit again, using the copy."),
    "guides_link": ("CoreForged can't use the folder you unzipped the kit into. It may have been moved or deleted, "
                    "or it may be a link to another folder. Copy the kit's zip into an ordinary folder on this "
                    "computer and unzip it there. Then install the kit again, using the copy."),
    "tools_failed": ("Your product is installed, but its tools didn't start. Ask Claude to dock it again, and if "
                     "they still don't start, write to corporate@coreforged.com."),
    # Beside a product in the list that the buyer doesn't own: the list shows every product, greying those out.
    "product_not_owned": "Not owned",
    # A product's Dock and Undock buttons, each followed by the product's name for a screen reader, and the line under
    # the product that says how a click went. A restart the change needs is said in the restart notice's words.
    "dock": "Dock",
    "undock": "Undock",
    "product_docking": "Docking…",
    "product_undocking": "Undocking…",
    "product_docked_now": "Docked. Its tools are ready in Claude.",
    "product_undocked_now": ("Undocked. Its tools are out of Claude's list, and it stays installed with everything you "
                             "made. Dock brings them back."),
    "product_docked_for_now": ("Docked, but CoreForged couldn't note that on this computer. Its tools are ready in "
                               "Claude."),
    "product_undocked_for_now": ("Undocked, but CoreForged couldn't note that on this computer. It docks again only "
                                 "when a task needs it."),
    "product_not_docked": "It isn't docked.",
    "product_not_claimed": ("Its license isn't claimed on this computer yet. Add it above with the Activation code from your "
                            "email."),
    "product_dock_failed": "CoreForged couldn't dock it. Ask Claude for CoreForged's status to see why.",
    "product_undock_failed": "CoreForged couldn't undock it. Please try again in a moment.",
    "product_busy": "CoreForged is busy with another change. Please try again in a moment.",
    "confirm_in_terminal": "A terminal window opened. Type y there to confirm; nothing changes until you do.",
    "run_in_terminal": "To confirm, open a terminal yourself and run:",
    "waiting_for_terminal": "Waiting for your y in the terminal window. The dock finishes by itself once you type it.",
    "terminal_wait_over": "No yes came from the terminal within 10 minutes. Press Dock to try again.",
    # Under the products list wherever it offers Dock and Undock (the gateway's page, until it ends): Claude Desktop
    # asks once for each of a product's tools, the first time Claude uses it.
    "desktop_asks_once": ("In Claude Desktop, the first use of each of a product's tools asks you once. Always "
                          "allow stops the question for that tool."),
    # A product's standing yes (bullet 14b): the switch's label, which a screen reader hears after the product's name;
    # the line under it, which says whether the yes is on and, when it is, since when ({since}, in the buyer's own
    # time) and how it was given; and how a click went, in the Dock lines' words where they fit. The command line's
    # page shows the label and the line alone, and one line saying where the switch is.
    "standing_switch": "Claude may dock this when a task needs it",
    "standing_on_menu": "On since {since}, set on this menu.",
    "standing_on_dialog": "On since {since}, set when Claude asked you.",
    "standing_on_terminal": "On since {since}, typed in a terminal.",
    "standing_on": "On.",
    # Why a product is off, and the one step that turns it on, on the menu (the wording is fixed buyer text).
    "standing_off_switch": "Off. Your system can't use or access it until you turn it on here.",
    "standing_off_unchecked": ("Off, because CoreForged couldn't check the file that keeps these switches. Turn it on "
                               "here to use it."),
    "standing_not_signed": ("CoreForged can't save this change yet, because it hasn't finished setting up on this "
                            "computer. Restart the program you use to access your AI, then try once more. If it "
                            "still fails, write to corporate@coreforged.com."),
    "standing_held": ("Some product switches can't be checked, so they've been paused. If you'd like to unpause "
                      "them, open a terminal, and type \"coreforged-mcp dock-keep\" to keep them, or "
                      "\"coreforged-mcp dock-clear\" to turn every product off."),
    "product_turned_off": ("This is turned off, so your system can't use it. Turn it on in your CoreForged menu to "
                           "use it."),
    "turned_off_notice": ("Your product is installed, but it's turned off. Turn it on in your CoreForged menu to "
                          "use it."),
    # The same two, when the off was made at the terminal with `coreforged-mcp dock-revoke`.
    "product_turned_off_terminal": ("You turned this off in your terminal, so your system can't use it. Turn it on "
                                    "in your CoreForged menu to use it."),
    "turned_off_terminal_notice": ("Your product is installed, and it stays off because you turned it off in your "
                                   "terminal. Turn it on in your CoreForged menu to use it."),
    "standing_off": "Off. Claude can't use this until you turn it on in your CoreForged menu.",
    "standing_saving": "Saving…",
    "standing_not_changed": "CoreForged couldn't change this just now. Please try again in a moment.",
    "standing_retired": ("CoreForged couldn't change the file, so the standing yes's signature was retired: each product "
                         "needs a new yes."),
    "standing_newer_retired": ("A newer CoreForged wrote the file, so the standing yes's signature was retired: each "
                               "product needs a new yes. Update CoreForged."),
    "standing_not_spent": ("CoreForged couldn't spend the yes for this one dock, so it can still count: turn its standing "
                           "yes off here."),
    # When the ledger couldn't record a change (no_ledger), so it wasn't made: trying again alone won't help.
    "standing_no_ledger": ("CoreForged couldn't save this change, no modifications were applied. Restart the "
                           "program you use to access your AI to try connecting again. If it still fails, contact "
                           "corporate@coreforged.com."),
    "standing_newer": "A newer CoreForged keeps this on this computer, so this one can't change it. Update CoreForged.",
    "standing_elsewhere": ("To turn a product on or off, ask Claude to open your CoreForged menu, then use the "
                           "switch under the product."),
}

# --- New lines, drafts. WORDS_DRAFT lists them, and WORDS holds them too. ---
WAITING_FOR_DRAFT = "Waiting for: {names}"
ACTIVATED_DRAFT = "{product} is activated."
ALREADY_ACTIVATED_DRAFT = ("{product} is already activated on this computer. Looking to add a different product? Use the "
                           "Activation code from that product's email.")
WRONG_PRODUCT_DRAFT = ("That code was for {product}, which isn't the product you're waiting for ({waiting}). To add "
                       "{waiting}, use the Activation code from its email.")
ADD_ANOTHER_DRAFT = "Add another product"
ADDED_THIS_VISIT_DRAFT = "Added in this visit"
RESTART_NOW_DRAFT = ("Restart once now: quit the program you use to access your AI completely and open it again. That "
                     "brings in {names}.")
RESTART_WHEN_READY_DRAFT = ("When you've added every product, restart once: quit the program you use to access your AI "
                            "completely and open it again. That brings in {names}.")
RESTART_NOT_NEEDED_DRAFT = "Your AI assistant already has the tools for {names}. There's nothing to restart."
BUNDLE_HEADING_DRAFT = "Your bundle"
BUNDLE_INSTALLED_DRAFT = "Installed. Waiting for its Activation code."
BUNDLE_CLAIMED_DRAFT = "Activated. Not docked yet."
BUNDLE_WAITING_RESTART_DRAFT = "Activated. It's ready after the restart."
BUNDLE_READY_DRAFT = "Ready."
# The pill of a row whose state line says the product is ready after the restart: the pill follows the line.
PRODUCT_AFTER_RESTART_DRAFT = "After restart"
PROGRESS_OPEN_DRAFT = "Open its progress page"
PROGRESS_OPENED_DRAFT = "Opened in your browser."
PROGRESS_NOT_OPENED_DRAFT = "CoreForged couldn't open it. Ask your AI assistant to open your progress page."
AGENT_LINE_OPENED_DRAFT = ("Your CoreForged menu is open in your browser: look for the CoreForged tab. To add a product, "
                           "paste the Activation code from your email there.")
AGENT_LINE_EMAIL_OPENED_DRAFT = ("Your CoreForged menu is open in your browser, at your email on file: look for the "
                                 "CoreForged tab.")
KEY_WAS_REMOVED_DRAFT = ("A key with that name was taken off this computer on purpose, and putting one back takes a terminal "
                         "and the name typed there. Pick another name, or use a terminal.")
KEY_HEADING_DRAFT = "Add a key"
KEY_LEDE_DRAFT = ("Paste a key from a service you use. It goes from this page to CoreForged on this computer, and nowhere "
                  "else. It never passes through your AI assistant.")
KEY_NAME_LABEL_DRAFT = "A name for the key"
KEY_SERVICE_LABEL_DRAFT = "The service it is for (optional)"
KEY_GRANT_LABEL_DRAFT = "Who may use it"
KEY_VALUE_LABEL_DRAFT = "The key"
KEY_SEND_DRAFT = "Add key"
KEY_SAVING_DRAFT = "Adding it…"
KEY_ADDED_DRAFT = "Added. The key is on this computer, encrypted. Your AI assistant can use it, and never sees it."
KEY_ADDED_RESTART_DRAFT = ("Added. The key is on this computer, encrypted. Restart the program you use to access your AI so "
                           "it picks the key up.")
KEY_MISSING_DRAFT = "Add a name and the key, then press Add key."
KEY_TOO_LONG_DRAFT = "That key is too long to add here. Add it in a terminal instead."
KEY_EXISTS_DRAFT = ("A key with that name is already on this computer, so nothing changed. Pick another name, or replace it "
                    "in a terminal.")
KEY_BAD_NAME_DRAFT = ("Check the name, the service and who may use it: letters, numbers, dots, dashes and underscores only. "
                      "Nothing was saved.")
KEY_BAD_VALUE_DRAFT = "CoreForged can't store that as a key. Check it and try again. Nothing was saved."
KEY_NOT_ADDED_DRAFT = "CoreForged couldn't add that key just now, and nothing was saved. Please try again in a moment."
KEY_NO_SESSION_DRAFT = "Adding a key here isn't set up on this computer yet. Use a terminal to add it."
ANSWERED_ELSEWHERE_DRAFT = ("This one is answered in your AI app's own prompt, at your terminal, or in the CoreForged menu you open with coreforged-mcp menu, not on this page. "
                            "The page can't tell that it was opened by you, so it takes no answer here for a step like this.")
STANDING_ELSEWHERE_DRAFT = ("Turning this on lets your AI use your keys, so it is done at your terminal or on a menu CoreForged opened in your "
                            "own browser. This page is independent of this session for security reasons.")
KEY_BUSY_DRAFT = "CoreForged is busy with another change. Please try again in a moment."
KEY_REPLACE_LABEL_DRAFT = "To replace a key that is already here, type its name"
KEY_EXISTS_REPLACE_DRAFT = ("To replace it, type its name in the box below, paste the new key again and press Add key.")
KEY_ADD_ELSEWHERE_DRAFT = "Nothing was saved."
KEY_ELSEWHERE_LEDE_DRAFT = ("This page can't add or replace a key. Run coreforged-mcp menu to open the page CoreForged makes "
                            "in your own browser, and add it there, or add it in a terminal window of your own.")
ADD_ELSEWHERE_DRAFT = ("This page can't add or replace a key. Open the page CoreForged makes in your own browser (run "
                       "coreforged-mcp menu) and add it there, or add it in a terminal window of your own: {command}")
WORDS_DRAFT: dict[str, str] = {
    "done": DONE_DRAFT, "done_no_product": DONE_NO_PRODUCT_DRAFT, "restart": DOCKS_WHEN_NEEDED_DRAFT,
    "waiting_for": WAITING_FOR_DRAFT, "activated": ACTIVATED_DRAFT, "already_activated": ALREADY_ACTIVATED_DRAFT,
    "wrong_product": WRONG_PRODUCT_DRAFT, "add_another": ADD_ANOTHER_DRAFT, "visit_heading": ADDED_THIS_VISIT_DRAFT,
    "restart_now": RESTART_NOW_DRAFT, "restart_when_ready": RESTART_WHEN_READY_DRAFT,
    "restart_not_needed": RESTART_NOT_NEEDED_DRAFT, "bundle_heading": BUNDLE_HEADING_DRAFT,
    "bundle_installed": BUNDLE_INSTALLED_DRAFT, "bundle_claimed": BUNDLE_CLAIMED_DRAFT,
    "bundle_waiting_restart": BUNDLE_WAITING_RESTART_DRAFT, "bundle_ready": BUNDLE_READY_DRAFT,
    "product_after_restart": PRODUCT_AFTER_RESTART_DRAFT,
    "progress_open": PROGRESS_OPEN_DRAFT, "progress_opened": PROGRESS_OPENED_DRAFT,
    "progress_not_opened": PROGRESS_NOT_OPENED_DRAFT, "agent_line_opened": AGENT_LINE_OPENED_DRAFT,
    "agent_line_email_opened": AGENT_LINE_EMAIL_OPENED_DRAFT, "key_was_removed": KEY_WAS_REMOVED_DRAFT,
    "key_heading": KEY_HEADING_DRAFT, "key_lede": KEY_LEDE_DRAFT,
    "key_name_label": KEY_NAME_LABEL_DRAFT, "key_service_label": KEY_SERVICE_LABEL_DRAFT,
    "key_grant_label": KEY_GRANT_LABEL_DRAFT, "key_value_label": KEY_VALUE_LABEL_DRAFT, "key_send": KEY_SEND_DRAFT,
    "key_saving": KEY_SAVING_DRAFT, "key_added": KEY_ADDED_DRAFT, "key_added_restart": KEY_ADDED_RESTART_DRAFT,
    "key_missing": KEY_MISSING_DRAFT, "key_too_long": KEY_TOO_LONG_DRAFT, "key_exists": KEY_EXISTS_DRAFT,
    "key_replace_label": KEY_REPLACE_LABEL_DRAFT, "key_exists_replace": KEY_EXISTS_REPLACE_DRAFT,
    "key_add_elsewhere": KEY_ADD_ELSEWHERE_DRAFT, "key_elsewhere_lede": KEY_ELSEWHERE_LEDE_DRAFT,
    "key_add_elsewhere_said": ADD_ELSEWHERE_DRAFT,
    "key_bad_name": KEY_BAD_NAME_DRAFT, "key_bad_value": KEY_BAD_VALUE_DRAFT, "key_not_added": KEY_NOT_ADDED_DRAFT,
    "answered_elsewhere": ANSWERED_ELSEWHERE_DRAFT, "standing_elsewhere": STANDING_ELSEWHERE_DRAFT, "key_no_session": KEY_NO_SESSION_DRAFT, "key_busy": KEY_BUSY_DRAFT,
}
# A product's colour, shades and mark are cfmcp_product_identity's: the page draws the mark's letters beside the product's
# name, in the product's colour, and serves the shades with its stylesheet (_page_files). It says no colour's name, since
# the mark is shown wherever the name is; the colour's name stays in the identity module for a place with no mark.
WORDS_DRAFT.update({f"mark_{one.plugin}": one.mark for one in product_identity.identities()})
# The cards for the asks the owner answers on their own screen: the heading over them and the buttons a card
# offers. The card shows the question in its own words, as the AI app's form and the terminal show it.
ASKS_HEAD_DRAFT = "Waiting for your answer"
ASK_YES_DRAFT = "Yes"
ASK_SKIP_DRAFT = "Skip"
ASK_NO_DRAFT = "No"
ASK_SENDING_DRAFT = "Sending your answer..."
ASK_LATER_DRAFT = "Later"
# A card for an answer typed in words (an address, an ID, a count): the box's label, for a screen reader, and the button that sends it. New, awaiting his yes.
ASK_TYPE_DRAFT = "Your answer"
ASK_SEND_DRAFT = "Send"
# A typed answer longer than the box takes (only a crafted post is): refused, and its card stays for a shorter one. New, awaiting his yes.
# The menu page's Your answers: the questions already answered, each with the choices to change it to (cfmcp_gate.answered_question_cards). New, awaiting his yes.
ANSWERS_HEAD_DRAFT = "Your answers"
ANSWERS_NOTE_DRAFT = "To change an answer, pick or type a new one."
ASK_TOO_LONG_DRAFT = "That answer is too long. Please shorten it and send it again."
WORDS_DRAFT.update({"asks_head": ASKS_HEAD_DRAFT, "ask_yes": ASK_YES_DRAFT, "ask_skip": ASK_SKIP_DRAFT, "ask_no": ASK_NO_DRAFT,
                    "ask_sending": ASK_SENDING_DRAFT, "ask_later": ASK_LATER_DRAFT, "ask_type": ASK_TYPE_DRAFT, "ask_send": ASK_SEND_DRAFT,
                    "answers_head": ANSWERS_HEAD_DRAFT, "answers_note": ANSWERS_NOTE_DRAFT,
                    "ask_too_long": ASK_TOO_LONG_DRAFT})
# The menu page's Your business folder: the row's heading (S19-R2b). New, awaiting his yes. [needs his yes]
FOLDER_HEAD_DRAFT = "Your business folder"
WORDS_DRAFT.update({"folder_head": FOLDER_HEAD_DRAFT})
WORDS_DRAFT.update(menu_extras.WORDS_DRAFT)
WORDS.update(WORDS_DRAFT)  # the page's script reads them from WORDS, with every other sentence

STEP_IDS = ("identity", "download", "guides", "tools", "next")
STEP_STATUSES = ("pending", "running", "done", "failed", "skipped")
RUNNING = ("sending", "verifying", "downloading", "installing", "decrypting", "docking")
FILLED_NOTICES = ("kit_kept", "kit_replaced")  # the notices that carry named fills (Steps.notice's ``fills``)
PIPELINE_STOPS = ("wrong_shard", "not_found", "revoked", "download_limit", "network_error", "server_error",
                  "email_needed", "email_check", "email_mismatch", "kit_refused")
STATES = ("ready", *RUNNING, "done", *PIPELINE_STOPS, "wrong_email", "expired", "too_many_tries")
EMAIL_ANSWERS = ("saved", "email_check", "not_saved", "server_error")

_ENDED = ("done", "expired", "too_many_tries")  # a claim answers 410
_TAKES_A_TRY = ("wrong_shard", "not_found", "email_mismatch")
# The pipeline may also end a try in wrong_email: an address the page's shape check passed but a stricter check refused.
_FAILS = (*PIPELINE_STOPS, "wrong_email")
_STEP_STATE = {"identity": "verifying", "download": "downloading", "guides": "decrypting", "tools": "docking"}
_EMAIL_WORDS = {"saved": "email_saved", "email_check": "email_check", "not_saved": "email_not_saved",
                "server_error": "server_error", "wrong_email": "wrong_email"}
_NO_EMAIL = {"present": False, "masked": None, "can_store": False}
# Each product field the page passes on, with the type it must have: a field missing or of another type answers None.
_PRODUCT_FIELDS = {"name": str, "display_name": str, "version": str, "status": str, "source": str, "owned": bool}
_DOCK_ROUTES = ("/dock", "/undock")
_STANDING_ROUTE = "/standing"
_GATE_ROUTE = "/gate"
_AGAIN_ROUTE = "/again"
_KEY_ROUTE = "/key"
_PROGRESS_ROUTE = "/progress"
_EXTRAS_ROUTES = menu_extras.ROUTES  # the owner's install of a kit and import of seeds: count, confirm, cancel
_PLUGIN_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")  # cfmcp_product_install's: no other shape reaches a hook
_CODE = re.compile(r"[a-z][a-z_]{0,47}")  # what a dock answer's code may be: never a path or an error's text
# A standing yes's since, in UTC to the second, and its by, as cfmcp_docked keeps them: a terminal's y, or for a yes
# given before this version, the menu's old switch or Claude's old dialog. The only shapes the page passes on.
_SINCE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00")
_OFF_WHY = ("switch", "unchecked")  # why a product shows off: the buyer's switch, or a file that couldn't be checked
_STANDING_BY = ("menu", "elicitation", "terminal", "claim")  # "claim": the yes a claim in the menu gives
_SHARD = re.compile(r"[0-9a-fA-F]{64}")
_LENGTH = re.compile(r"[0-9]{1,9}")
_PLACEHOLDER = re.compile(r"\{\{([a-z_]+)\}\}")

CONTENT_SECURITY_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                           "connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
SECURITY_HEADERS = (
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Content-Security-Policy", CONTENT_SECURITY_POLICY),
)


@dataclass(frozen=True)
class ClaimRequest:
    """One claim as the page sent it: the shard with every whitespace character removed, the email stripped (None
    when the page sent none), and whether the buyer confirmed an email the typo check questioned. The repr shows
    neither the shard nor the email."""
    shard: str = field(repr=False)
    email: str | None = field(repr=False)
    confirm_email: bool = False


class Steps:
    """What a pipeline reports through, for one try. Thread-safe. Once the try has ended (fail or finish, the page's
    expiry, or the page stopping), every call is ignored, so a pipeline still running can't change a later try. A
    wrong argument raises ValueError, which ends the try in server_error like any error the pipeline raises.

    stopped says whether the try has ended. It adds to the page's contract and changes none of the calls above. A
    pipeline reads it before each step that changes the machine (the download, the install, the guides, the dock) and
    goes no further once it is True, because no page is left to show what it does."""

    def __init__(self, page: _Page, number: int):
        self._page = page
        self._number = number

    def step(self, step_id: str, status: str, note: str | None = None) -> None:
        """Set a step's status, with ``note``, a key of WORDS, whose sentence shows beside it. A step set running
        names the page's state: identity verifying, download downloading, guides decrypting, tools docking."""
        if step_id not in STEP_IDS or status not in STEP_STATUSES or (note is not None and note not in WORDS):
            raise ValueError("step takes a step id, a step status, and a key of WORDS or None as the note")
        self._page._step(self._number, step_id, status, note)

    def phase(self, state: str) -> None:
        """Name the running state where one step covers two: the download step covers downloading and installing."""
        if state not in RUNNING[1:]:
            raise ValueError("phase takes a running state")
        self._page._phase(self._number, state)

    def notice(self, key: str, n: int | None = None, fills: dict[str, str] | None = None) -> None:
        """Add the WORDS sentence ``key`` under the message, without ending the try. Each shows once. ``n``, a number of
        guides, fills the sentence's {n}: a sentence that has one needs it, and one that has none ignores it. ``fills``
        fill its other fields, each a short line of printable text by name (the claim's kept and replaced notices: the
        product, the versions, the signed record); a notice in FILLED_NOTICES needs them, and no other takes any."""
        if key not in WORDS or not (n is None or (isinstance(n, int) and not isinstance(n, bool) and n >= 0)):
            raise ValueError("notice takes a key of WORDS, and a count or None")
        if n is None and "{n}" in WORDS[key]:
            raise ValueError(f"{key} needs the count")
        if (fills is not None) != (key in FILLED_NOTICES):
            raise ValueError(f"{key} {'takes no fills' if key not in FILLED_NOTICES else 'needs its fills'}")
        if fills is not None:
            if not (isinstance(fills, dict) and all(isinstance(name, str) and isinstance(value, str)
                                                    and 0 < len(value) <= 200 and value.isprintable()
                                                    for name, value in fills.items())):
                raise ValueError("notice's fills are short lines of printable text, by name")
            try:
                WORDS[key].format(**fills)
            except (KeyError, IndexError):
                raise ValueError(f"{key} needs a fill the call left out") from None
        self._page._notice(self._number, key, n, fills)

    def fail(self, state: str, masked_email: str | None = None, refusal: str | None = None) -> None:
        """End the try in one of the pipeline's stop states, or in wrong_email when a stricter check than the page's
        refused the address. wrong_shard, not_found and email_mismatch each take a try. ``masked_email``, an
        already-masked form and never the email itself, fills {masked}; email_check needs it. ``refusal`` is the
        sentence kit_refused shows in place of its own words (cfmcp_kit_signature.menu_refusal), and only it takes one."""
        if state not in _FAILS or not (masked_email is None or isinstance(masked_email, str)):
            raise ValueError("fail takes a stop state and a masked email or None")
        if refusal is not None and (state != "kit_refused" or not isinstance(refusal, str) or not refusal.strip()
                                    or len(refusal) > 1000 or not refusal.isprintable()):
            raise ValueError("only kit_refused takes a refusal, as one short line of printable text")
        if masked_email is None and "{masked}" in WORDS[state]:
            raise ValueError(f"{state} needs the masked email")
        self._page._fail(self._number, state, masked_email, refusal)

    def finish(self, product_name: str | None = None) -> None:
        """End the try in done. ``product_name`` fills the done sentence's {product}."""
        if not (product_name is None or isinstance(product_name, str)):
            raise ValueError("finish takes a product name or None")
        self._page._finish(self._number, product_name)

    @property
    def stopped(self) -> bool:
        """True once this try has ended, for any reason: the pipeline's own fail or finish, the last try taken, the
        page's expiry, or the page stopping (stop_page, a new page replacing it, or its server's own stop at its time).
        Never True while the try is live."""
        return self._page._ended(self._number)


Pipeline = Callable[[ClaimRequest, Steps], None]  # runs in a background thread
ListProducts = Callable[[], list]  # -> [{"name", "display_name", "version", "status", "source", "owned"}, ...]
EmailStatus = Callable[[], dict]  # -> {"present": bool, "masked": str | None, "can_store": bool}
UpdateEmail = Callable[[str, bool], dict]  # (email, confirm_email) -> {"state": one of EMAIL_ANSWERS, "masked"}
DockProduct = Callable[[str], dict]  # a plugin's name -> {"docked": bool, "code": str | None, "restart_needed": bool}
StandingYes = Callable[[], dict]  # -> {plugin name: {"on": bool, "since": str | None, "by": str | None}, ...}
SwitchStandingYes = Callable[[str, bool], dict]  # (a plugin's name, on) -> {"on", "since", "by", "code": str | None}
AddKey = Callable[[object], dict]  # (a KeyRequest) -> {"added": bool, "code": str | None, "restart_needed": bool}
ClaimedProducts = Callable[[], object]  # -> the plugin names a licence is claimed for on this computer, as a set or a list


def _no_pipeline(request: ClaimRequest, steps: Steps) -> None:
    steps.fail("server_error")  # a page nothing is wired to can't pretend to claim


def _no_products() -> list:
    return []


def _no_email_status() -> dict:
    return dict(_NO_EMAIL)


def _no_email_update(email: str, confirm_email: bool) -> dict:
    return {"state": "server_error", "masked": None}


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _fill(text: str, **values: str | None) -> str:
    for name, value in values.items():
        if value is not None:
            text = text.replace("{" + name + "}", value)
    return text


def _shard(raw: str) -> str | None:
    """The shard with every whitespace character removed, or None unless that is 64 hex characters."""
    shard = "".join(raw.split())
    return shard if _SHARD.fullmatch(shard) else None


def _email(raw: str) -> str | None:
    """The email stripped of surrounding whitespace, or None unless it then has at most 254 characters, exactly one
    "@" and no whitespace or control character. The email store checks it more strictly."""
    email = raw.strip()
    if len(email) > 254 or email.count("@") != 1:
        return None
    if any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf", "Cs") for ch in email):
        return None
    return email


def _json_object(raw: bytes) -> dict | None:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, or nested past Python's limit
        return None
    return payload if isinstance(payload, dict) else None


def _claim_fields(payload: dict | None) -> tuple[str, str | None, bool] | None:
    if payload is None:
        return None
    shard, email, confirm = payload.get("shard"), payload.get("email"), payload.get("confirm_email", False)
    if not isinstance(shard, str) or not isinstance(confirm, bool):
        return None
    if "email" in payload and not isinstance(email, str):
        return None
    return shard, email, confirm


def _email_fields(payload: dict | None) -> tuple[str, bool] | None:
    if payload is None:
        return None
    email, confirm = payload.get("email"), payload.get("confirm_email", False)
    if not isinstance(email, str) or not isinstance(confirm, bool):
        return None
    return email, confirm


def _email_outcome(answer: object, email: str) -> tuple[str, str | None]:
    """The update hook's answer as (state, masked), or server_error for anything it shouldn't have said: an unknown
    state, a masked form that isn't a string or is the email itself, or no masked form where the sentence needs one."""
    if not isinstance(answer, dict):
        return "server_error", None
    state, masked = answer.get("state"), answer.get("masked")
    if not isinstance(state, str) or state not in _EMAIL_WORDS or not (masked is None or isinstance(masked, str)):
        return "server_error", None
    if masked is not None and masked.strip().lower() == email.lower():
        return "server_error", None
    if masked is None and "{masked}" in WORDS[_EMAIL_WORDS[state]]:
        return "server_error", None
    return state, masked


def _email_answer(state: str, masked: str | None) -> dict:
    return {"state": state, "masked": masked, "message": _fill(WORDS[_EMAIL_WORDS[state]], masked=masked)}


def _dock_fields(payload: dict | None) -> str | None:
    """The name a dock or an undock asks for, from a body that is exactly {"name": <str>}, else None."""
    if payload is None or set(payload) != {"name"} or not isinstance(payload["name"], str):
        return None
    return payload["name"]


def _dock_answer(name: str | None, docked: bool | None, code: str | None, restart_needed: bool) -> dict:
    return {"name": name, "docked": docked, "code": code, "restart_needed": restart_needed}


def _dock_outcome(name: str, answer: object) -> dict:
    """The hook's answer as the route gives it, or server_error with the state after unknown (docked None) for anything
    it shouldn't have said: docked or restart_needed not True or False, or a code that isn't None or a short code."""
    if isinstance(answer, dict):
        docked, code, restart_needed = answer.get("docked"), answer.get("code"), answer.get("restart_needed")
        if (isinstance(docked, bool) and isinstance(restart_needed, bool)
                and (code is None or isinstance(code, str) and _CODE.fullmatch(code))):
            return _dock_answer(name, docked, code, restart_needed)
    return _dock_answer(name, None, "server_error", False)


# The two kits whose page script once sent no product. A payload that names none is still taken for their gates' and
# questions' names, and for no other kit's: every kit the line makes names its sign-off gate sign_off, so which copies load
# would decide whose it was.
_KITS_THAT_SENT_NO_PRODUCT = ("digital-analytics", "paid-media")


def _gate_owner(gate_name: str, plugin: object = None) -> tuple[object, str] | None:
    """The gate this name stands for in one kit's journey and the journey file its step is recorded in, or None. The
    kits are the ones the page serves: the table's kits whose journey declares GATES, found where the buyer has them,
    docked in this gateway, else installed in their home, else in the source tree (cfmcp_gate.gate_kits). Which file the
    verdict lands in is the gateway's to say, and it is the file the product's own advance() reads.

    The payload names the kit by its plugin's name, as the confirm for all does, because two kits can declare one name
    (every kit the line makes names its sign-off sign_off), and a name alone can't say whose it is. A plugin that isn't
    a served kit, or a name that kit doesn't declare, is None.

    An old payload that names no kit (``plugin`` None) is taken only for Digital Analytics' and Paid Media's names, the
    two kits whose page script once sent none, and only when exactly one of them declares the name; it is None
    otherwise. It then lands in that kit's journey, never another's. DAM and Paid Media share no name, so theirs are
    found as they were."""
    from coreforged_mcp.cfmcp_gate import gate_kit, gate_kits

    def declared(journey) -> tuple[object, str] | None:
        gate = journey.GATES.get(gate_name)
        if gate is None:  # discovery's questions answer here as gates do
            questions = getattr(journey, "QUESTIONS", None)
            gate = questions.get(gate_name) if isinstance(questions, dict) else None
        return (gate, journey.JOURNEY_PATH) if gate is not None else None

    if plugin is not None:
        kit = gate_kit(plugin)
        return declared(kit[1]) if kit is not None and kit[0].plugin == plugin else None
    owners = [owner for owner in (declared(journey) for product, journey in gate_kits()
                                  if product.plugin in _KITS_THAT_SENT_NO_PRODUCT) if owner is not None]
    return owners[0] if len(owners) == 1 else None


def _kit_of_the_gate(gate_name: str, plugin: object) -> str | None:
    """The plugin of the kit _gate_owner takes ``gate_name`` for: the one the payload names, else, for an old payload that names none, the one
    kit of those that sent none whose journey declares the name; None when there isn't exactly one."""
    if isinstance(plugin, str):
        return plugin
    from coreforged_mcp.cfmcp_gate import gate_kits
    names = [product.plugin for product, journey in gate_kits() if product.plugin in _KITS_THAT_SENT_NO_PRODUCT
             and (gate_name in journey.GATES or gate_name in (getattr(journey, "QUESTIONS", None) or {}))]
    return names[0] if len(names) == 1 else None


def _kit_waiting(kit_waits, plugin: object, gate_name: str) -> str | None:
    """The words a kit's gate answer waits with, from the gateway's ``kit_waits`` hook, or None when it can be taken: no hook, no kit named, or a
    kit that can answer. A hook that raises raises here, so the route records nothing."""
    if kit_waits is None:
        return None
    named = _kit_of_the_gate(gate_name, plugin)
    words = kit_waits(named) if named is not None else None
    return words if isinstance(words, str) and words else None


def _confirm_answer(plugin: object, answer: str) -> tuple[int, dict]:
    """The page's answer to one confirm for all: {"gate": "reopened", "product": <plugin>,
    "answer": str}. Each product keeps its own journey, so the payload names the product, and the gateway finds its
    journey file where the buyer has it, as for a gate. The answer goes to confirm_reopened with the page as its
    source."""
    from coreforged_mcp.cfmcp_gate import gate_kit
    kit = gate_kit(plugin)
    if kit is None or kit[0].plugin != plugin:  # a served kit, by its plugin's name
        return 400, {"error": "bad_request"}
    import asyncio
    from coreforged_mcp.cfmcp_gate import confirm_reopened
    journey = kit[1]
    try:
        result = asyncio.run(confirm_reopened(None, journey.JOURNEY_PATH, journey.GATES,
                                              getattr(journey, "STEP_LABELS", None), page_answer=answer))
    except Exception:
        return 500, {"error": "server_error"}
    return 200, {"verdict": result["verdict"], "assumption": result["assumption"], "source": result["source"]}


def _reopen_card_answer(plugin: object, answer: str, owner_screen: bool, name: object, kit_waits=None) -> tuple[int, dict]:
    """The page's answer to the card for one confirm for all (cfmcp_gate.reopen_card_for): {"gate": "reopened", "product", "name": the card's id, "answer"}. It has the
    protections the other cards have: only the owner's own page takes it (any other gets ANSWERED_ELSEWHERE_DRAFT and nothing is recorded), and an id that is not the
    card the kit shows now, answered, changed or never given, takes nothing and is written in the owner's log. The answer is then the route's own (_confirm_answer),
    recorded as the page's."""
    from coreforged_mcp.cfmcp_gate import CARD_CLOSED_DRAFT, log_owner_event, reopen_card_for
    if not owner_screen:  # first: only the owner's own page hears anything about a card
        return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
    try:
        card = reopen_card_for(plugin) if isinstance(plugin, str) else None
        if card is not None and card["id"] == name:
            held = _kit_waiting(kit_waits, plugin, REOPEN_GATE)
            if held is not None:  # the copy the gateway runs isn't the installed one: the answer waits for the restart
                return 200, {"verdict": "not_yet", "assumption": held, "source": None, "restart": True}
    except Exception:
        return 500, {"error": "server_error"}
    if card is None or card["id"] != name:
        log_owner_event("an answer for no open ask", "refused", "the menu page")
        return 200, {"verdict": "not_yet", "assumption": CARD_CLOSED_DRAFT, "source": None}
    return _confirm_answer(plugin, answer)


REOPEN_GATE = "reopened"  # cfmcp_gate.REOPENED, the gate name a confirm for all carries


def _confirm_covers_consequential(plugin: object) -> bool:
    """Whether the one confirm for all would count a step whose way is consequential (it publishes, spends, sends, deletes or uses a key, or declares nothing)
    in this kit's journey: only the owner's own screen answers it."""
    from coreforged_mcp.cfmcp_gate import consequential_way, gate_kit, read_journey, reopened_waiting
    kit = gate_kit(plugin)
    if kit is None:
        return False
    by_step = {one.step: one for one in kit[1].GATES.values()}
    return any(consequential_way(check) for step in reopened_waiting(read_journey(kit[1].JOURNEY_PATH)) if step in by_step
               for check in by_step[step].paths.values())


def _early_sign_off(plugin: object, gate_name: str) -> str | None:
    """The words for an owner's answer to a kit's sign-off that can't count yet, or None. The page asks the kit's journey what
    the sign-off still waits on (the sign_off_waits_on it stamps), as the journey decides whether a yes counts: only one given
    after that work is done does. With work left the answer came early and is recorded nowhere, so the owner is asked once,
    when it counts. None for a gate that isn't the kit's sign-off, for a journey that stamps no such function (every kit but
    the line's), and for a sign-off with nothing left. A journey that can't say raises, and the caller records nothing."""
    from coreforged_mcp.cfmcp_gate import gate_kit
    kit = gate_kit(plugin)
    journey = kit[1] if kit is not None and kit[0].plugin == plugin else None
    waits_on = getattr(journey, "sign_off_waits_on", None)
    if not callable(waits_on) or gate_name != getattr(journey, "SIGN_OFF_GATE", None):
        return None
    left = waits_on()
    if not left:
        return None
    labels = getattr(journey, "STEPS", None)
    labels = labels if isinstance(labels, dict) else {}
    todo = "; ".join(f"step {step} ({labels[step]})" if step in labels else f"step {step}" for step in left)
    return (f"That came early, so your answer was not recorded. Still to do: {todo}. You will be asked again once that is "
            "done.")


def _owner_ask_answer(pending, take, answer: str, owner_screen: bool, name: object, answered=None) -> tuple[int, dict]:
    """The page's answer to a question the gateway asks the owner for itself (a key's removal, a run of a tracker plan). Both are
    consequential: only a page the gateway opened in the owner's own browser takes the answer, and the gate engine records it as the
    page's. The page posts back the name it showed (what ``pending`` says is asked now); an answer that names another, or none, is a
    bad_request and records nothing, so a yes to one question is never read as a yes to the next. The page's card posts the ask's card
    id (cfmcp_gate.ask_id), never its name; the name itself is still taken. An ask the owner already answered here is closed everywhere:
    a second click, a reload or a replayed request is told "You already answered this." (``answered``) and takes nothing again."""
    from coreforged_mcp.cfmcp_gate import ALREADY_GIVEN_DRAFT, ask_id, log_owner_event
    if not owner_screen:  # first: only the owner's own page hears anything about an ask, "already" included
        return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
    asked = pending()
    if asked is None or not isinstance(name, str) or name not in (asked, ask_id(asked)):
        if answered is not None and isinstance(name, str) and answered(name):
            log_owner_event("a replay of an answer already given", "refused", "the menu page")
            return 200, {"verdict": "already", "assumption": ALREADY_GIVEN_DRAFT, "source": None}
        log_owner_event("an answer for no open ask", "refused", "the menu page")
        return 400, {"error": "bad_request"}
    import asyncio
    try:
        result = asyncio.run(take(answer, asked))
    except Exception:
        return 500, {"error": "server_error"}
    if result is None:
        return 400, {"error": "bad_request"}
    return 200, {"verdict": result["verdict"], "assumption": result["assumption"], "source": result["source"]}


def _removal_answer(answer: str, owner_screen: bool, name: object = None) -> tuple[int, dict]:
    """The route's answer to the question whether the KeyRing may remove the key the AI asked about (``name``, posted back from what the
    page showed: pending_removal()). The page draws a removal card for it (cfmcp_gate.owner_ask_cards), with No first, and this
    route is where the card's answer arrives. It takes it as the page's only from the owner's own page, and only for the key it names.
    The owner can also answer in the AI app's own form, or run `coreforged-mcp keyring remove <name>` at their terminal, which asks for
    the key's name."""
    from coreforged_mcp.cfmcp_gate import answered_removal, pending_removal, take_removal_answer
    return _owner_ask_answer(pending_removal, take_removal_answer, answer, owner_screen, name, answered_removal)


def _spend_answer(answer: str, owner_screen: bool, name: object = None) -> tuple[int, dict]:
    """The route's answer to the question whether the AI may run a tracker plan (``name``: the ask's own name, pending_spend(), which a
    page posts back as it was given; it is a key for matching the yes, made of the site, the kit's estimate and the plan's digest, not
    words for the owner, and the question the owner is asked names no cost). The page draws a card for it (cfmcp_gate.owner_ask_cards), and this
    route is where the card's answer arrives, taken only from the owner's own page and only for the plan it names. The owner can also answer in
    the AI app's own form."""
    from coreforged_mcp.cfmcp_gate import answered_spend, pending_spend, take_spend_answer
    return _owner_ask_answer(pending_spend, take_spend_answer, answer, owner_screen, name, answered_spend)


def _log_owner(event: str, outcome: str, detail: object = "") -> None:
    """The owner's log (cfmcp_gate.log_owner_event), which never holds up the page."""
    try:
        from coreforged_mcp.cfmcp_gate import log_owner_event
        log_owner_event(event, outcome, detail)
    except Exception:
        pass


def _kit_card_answer(answer: str, owner_screen: bool, name: object) -> tuple[int, dict]:
    """The page's answer to a card a docked kit asked for (the findings ledger's proposals): Yes, No or Later. It has the protections the removal and
    spend cards have. Only the owner's own page takes it: on any other the answer is ANSWERED_ELSEWHERE_DRAFT and nothing is recorded, and no other page is
    shown the card. The page posts the card's id, never the entry's name, and an id no open card has takes nothing and is written in the owner's log. A card
    already answered here is told "You already answered this." and takes nothing again. A yes or a no the kit kept is written in the owner's log, with no
    words. The kit seals only if the proposal still reads as the card showed it."""
    from coreforged_mcp.cfmcp_gate import ALREADY_GIVEN_DRAFT, CARD_CLOSED_DRAFT, kit_card_answered, log_owner_event, take_kit_card_answer
    if not owner_screen:  # first: only the owner's own page hears anything about a card, "already" included
        return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
    try:
        reply = take_kit_card_answer(name, answer)
    except Exception:
        return 500, {"error": "server_error"}
    if reply is None:
        if isinstance(name, str) and kit_card_answered(name):
            log_owner_event("a replay of an answer already given", "refused", "the menu page")
            return 200, {"verdict": "already", "assumption": ALREADY_GIVEN_DRAFT, "source": None}
        log_owner_event("an answer for no open ask", "refused", "the menu page")
        return 200, {"verdict": "not_yet", "assumption": CARD_CLOSED_DRAFT, "source": None}
    return 200, {"verdict": reply.get("verdict"), "assumption": reply.get("assumption", ""), "source": reply.get("source")}


def _listed_ask_answer(answer: str, owner_screen: bool, name: object, kit_waits=None) -> tuple[int, dict]:
    """The page's answer to a card for a question waiting on the owner, for any product (cfmcp_gate.listed_ask_cards), whichever app or terminal opened the page.
    It has the protections the kit cards have: only the owner's own page takes it (any other gets ANSWERED_ELSEWHERE_DRAFT and nothing is recorded), and an id no
    listed ask has, answered or changed, takes nothing and is written in the owner's log. The answer is then taken by the gate route (_gate_answer) for the kit
    and gate the list names, which records it through answer_from_buyer as the page's, the path the terminal's `coreforged-mcp gate` records by. A card is taken only while the kit still declares that
    question with the list's words, choices and fact (cfmcp_gate.listed_ask_still_asks); otherwise nothing is recorded, the ask leaves the list and the answer is
    CARD_CLOSED_DRAFT; while the saved answers can't be read, the ask stays and the answer is ANSWERS_UNREADABLE_DRAFT."""
    from coreforged_mcp.cfmcp_gate import (ANSWERS_UNREADABLE_DRAFT, ASK_TYPED_LIMIT, CARD_CLOSED_DRAFT, TEXT_ANSWER_LIMIT, _UNREADABLE, _on_record, drop_listed_ask, listed_ask_for_card,
                                           listed_ask_still_asks, log_owner_event)
    if not owner_screen:  # first: only the owner's own page hears anything about a card
        return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
    try:
        ask = listed_ask_for_card(name)
        owner = _gate_owner(ask["gate"], ask["product"]) if ask is not None else None
        if owner and owner[0].question and _on_record(owner[0]) is _UNREADABLE:  # the saved answers can't be read: the card was neither answered nor changed, so it stays, and the reply says the answers can't be read
            return 200, {"verdict": "not_yet", "assumption": ANSWERS_UNREADABLE_DRAFT, "source": None}
        if ask is not None and not listed_ask_still_asks(ask, owner, answer):
            drop_listed_ask(ask)  # its kit or question is gone, or the list's words aren't the question's: the card goes, and nothing is recorded
            ask = None
    except Exception:
        return 500, {"error": "server_error"}
    if ask is None:
        log_owner_event("an answer for no open ask", "refused", "the menu page")
        return 200, {"verdict": "not_yet", "assumption": CARD_CLOSED_DRAFT, "source": None}
    if ask.get("kind", "choice") in ("words", "text") and len(answer) > (TEXT_ANSWER_LIMIT if ask.get("kind") == "text" else ASK_TYPED_LIMIT):  # more than the box takes: refused, and the card stays for a shorter answer
        return 200, {"verdict": "unclear", "assumption": ASK_TOO_LONG_DRAFT, "source": None}
    return _gate_answer({"gate": ask["gate"], "product": ask["product"], "answer": answer}, owner_screen=True, kit_waits=kit_waits)


def _change_answer(answer: str, owner_screen: bool, name: object, kit_waits=None) -> tuple[int, dict]:
    """The page's answer to a card for a question the owner already answered (cfmcp_gate.answered_question_cards), which changes it as `coreforged-mcp gate <product> <question>` does at
    a terminal. Only the owner's own page takes it (any other gets ANSWERED_ELSEWHERE_DRAFT and nothing is recorded), and only for the card shown now: an id of an answer since changed, of a
    question the terminal would not change (no answer on record, one that acts on its answer, a step), or never given takes nothing and is written in the owner's log. The answer must be one
    of the card's choices, or typed words that fit the box; it is then taken by the gate route (_gate_answer) for that product's question, as the page's, through the terminal's own checks."""
    from coreforged_mcp.cfmcp_gate import ASK_TYPED_LIMIT, CARD_CLOSED_DRAFT, TEXT_ANSWER_LIMIT, answered_question_for_card, log_owner_event
    if not owner_screen:  # first: only the owner's own page hears anything about a card
        return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
    try:
        found = answered_question_for_card(name)
    except Exception:
        return 500, {"error": "server_error"}
    if found is None or (answer not in found[0]["choices"] if not found[0].get("words") else not answer.strip()):
        log_owner_event("an answer for no open ask", "refused", "the menu page")
        return 200, {"verdict": "not_yet", "assumption": CARD_CLOSED_DRAFT, "source": None}
    if found[0].get("words") and len(answer) > (TEXT_ANSWER_LIMIT if found[0].get("multiline") else ASK_TYPED_LIMIT):  # more than the box takes: refused, and the card stays
        return 200, {"verdict": "unclear", "assumption": ASK_TOO_LONG_DRAFT, "source": None}
    from coreforged_mcp.cfmcp_gate import bump_change_generation
    status, reply = _gate_answer({"gate": found[1], "product": found[0]["product"], "answer": answer}, owner_screen=True, kit_waits=kit_waits)
    if status == 200 and reply.get("verdict") == "pass":
        bump_change_generation(found[0]["product"], found[1])  # the cards made before this change name no card, whichever answer comes back
    return status, reply


_FOLDER_DONE: set = set()  # the card ids the owner answered here with a pass: a second press is told "You already answered this."


def _folder_cards() -> list:
    """The business folder's open questions as cards for GET /status (cfmcp_business_folder.page_cards), on the owner's own page only; the question's own
    words, the choices it offers and a card id, never a business's id or a path of their own."""
    try:
        from coreforged_mcp import cfmcp_business_folder as folder
        return [dict(card, gate=folder.FOLDER_GATE) for card in folder.page_cards()]
    except Exception:
        return []


def _page_folder() -> dict | None:
    """The row "Your business folder" for GET /status (cfmcp_business_folder.folder_row), on the owner's own page only."""
    try:
        from coreforged_mcp import cfmcp_business_folder as folder
        return folder.folder_row()
    except Exception:
        return None


def _folder_answer(answer: str, owner_screen: bool, name: object, typed: object = None) -> tuple[int, dict]:
    """The page's answer to a card for a business folder question, or to the where control (cfmcp_business_folder.page_answer, page_where). It has the
    protections the other cards have: only the owner's own page takes it (any other gets ANSWERED_ELSEWHERE_DRAFT and nothing is read or changed), the page
    posts the card's id and never a path of its own, an id no open question has takes nothing and is written in the owner's log, and a card already
    answered here is told "You already answered this." The answer is the owner's own yes, from their own screen, through the same settle call chat makes;
    a typed place goes through the module's place rules. The owner's log says what happened and where, never the folder."""
    from coreforged_mcp.cfmcp_gate import ALREADY_GIVEN_DRAFT, CARD_CLOSED_DRAFT, log_owner_event
    if not owner_screen:  # first: only the owner's own page hears anything about a card, "already" included
        return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
    if typed is not None and (not isinstance(typed, str) or len(typed) > 500):  # more than the box takes: refused, and the card stays
        return 200, {"verdict": "unclear", "assumption": ASK_TOO_LONG_DRAFT, "source": None}
    try:
        from coreforged_mcp import cfmcp_business_folder as folder
        reply = folder.page_where(typed) if name == folder.WHERE_ID and answer == "where" else folder.page_answer(name, answer, typed)
    except Exception:
        return 500, {"error": "server_error"}
    if reply is None:
        if isinstance(name, str) and name in _FOLDER_DONE:
            log_owner_event("a replay of an answer already given", "refused", "the menu page")
            return 200, {"verdict": "already", "assumption": ALREADY_GIVEN_DRAFT, "source": None}
        log_owner_event("an answer for no open ask", "refused", "the menu page")
        return 200, {"verdict": "not_yet", "assumption": CARD_CLOSED_DRAFT, "source": None}
    if reply["verdict"] == "pass" and isinstance(name, str):
        if len(_FOLDER_DONE) > 200:
            _FOLDER_DONE.clear()
        _FOLDER_DONE.add(name)
    log_owner_event("menu business folder answer", "refused" if reply["verdict"] == "unclear" else "answered", "the menu page")
    return 200, {"verdict": reply["verdict"], "assumption": reply["words"], "source": "page"}


def _extras_elsewhere() -> dict:
    """The answer to an install or a seed import asked on a page that isn't the owner's own: the words a card's answer gets there. Nothing was read or written."""
    return {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "message": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}


def _page_log(owner_screen: bool) -> str | None:
    """The owner's log, checked, in a line for GET /status (cfmcp_gate.owner_log_line): whole, or the first broken entry. Only on a page
    the gateway opened in the owner's own browser."""
    if not owner_screen:
        return None
    try:
        from coreforged_mcp.cfmcp_gate import owner_log_line
        return owner_log_line()
    except Exception:
        return None


def _list_waiting(owner_screen: bool) -> None:
    """List every question and step the owner can answer now in a served kit (cfmcp_gate.list_waiting_questions), so GET /status draws a card for each, asked through the gate tool or not. Only on a page the
    gateway opened in the owner's own browser, the one place a card is drawn, and it never holds the page up."""
    if not owner_screen:
        return
    try:
        from coreforged_mcp.cfmcp_gate import list_waiting_questions
        list_waiting_questions()
    except Exception:
        pass


def _page_asks(owner_screen: bool) -> list:
    """The cards for GET /status: one for each ask open now that the owner answers on their own screen (cfmcp_gate.owner_ask_cards),
    only on a page the gateway opened in the owner's own browser, the one place a card's answer counts. Each has the ask's card id, the
    question in its own words as asked now, and the answers it offers; never the ask's name. A browser permission the owner gave an AI
    doesn't hide them: an AI that drives the owner's browser can reach the card, and that is accepted."""
    if not owner_screen:
        return []
    try:
        from coreforged_mcp.cfmcp_gate import owner_ask_cards
        return owner_ask_cards() + _folder_cards()
    except Exception:
        return _folder_cards()


def _page_answers(owner_screen: bool) -> list:
    """The cards for GET /status's Your answers: one for each question the owner already answered that they can change (cfmcp_gate.answered_question_cards), only on a page the
    gateway opened in the owner's own browser, the one place a change counts."""
    if not owner_screen:
        return []
    try:
        from coreforged_mcp.cfmcp_gate import answered_question_cards
        return answered_question_cards()
    except Exception:
        return []


def _gate_answer(payload: dict | None, *, owner_screen: bool, kit_waits=None) -> tuple[int, dict]:
    """POST /<token>/gate: the buyer's answer to a gate question from the page.

    The payload is {"gate": str, "product": <plugin>, "answer": str}. A "path" is accepted and ignored: the gateway picks
    the gate from its product and name, the journey file from the gate, and the path from the journey
    (resolve_page_path). A product that isn't a served kit, or a gate that kit doesn't declare, is a bad_request. The
    old payload without a "product" is taken only for a name exactly one served kit declares (_gate_owner). The answer
    goes to answer_from_buyer, the one place a gate's answer is read and its verdict recorded, with the page as its
    source; only this route hands it a typed answer, and no tool can. The page cards themselves come later.

    A kit's sign-off answer that can't count yet (the journey's sign_off_waits_on lists work still open) is answered
    200 "refuse" with what is left and recorded nowhere, so the owner is asked once, when the yes counts
    (_early_sign_off).

    ``owner_screen`` says whether the page's cookie came from a visit by an address the gateway launched in the buyer's own browser
    and no reply held. A way that spends, publishes, sends, deletes or uses a key, or declares nothing, takes the answer only then:
    on any other page it comes back with ANSWERED_ELSEWHERE_DRAFT and nothing is recorded. A way marked pacing takes it as before, except a text question, a question the chat
    takes only against its card (Gate.chat_needs_ask_id: the findings ledger's keep or drop, DAM's PageSpeed key offer) and a change to an answer on record, which only the owner's own screen answers.

    ``kit_waits``, the gateway's hook (open_page), says for a kit's plugin the words its gate answer waits with while the copy the gateway runs
    isn't the one installed (a kit installed again or removed since it docked, or a record that can't be read now): the answer comes back 200
    "not_yet" with those words and ``restart`` true, and the journey's reads aren't run and nothing is recorded, as the kit's own tools wait. A
    page the gateway doesn't run passes none.
    """
    if payload is None:
        return 400, {"error": "bad_request"}
    gate_name = payload.get("gate")
    path_name = payload.get("path", "default")  # accepted for the old payload; never used
    answer = payload.get("answer")
    if not isinstance(gate_name, str) or not isinstance(path_name, str):
        return 400, {"error": "bad_request"}
    if not isinstance(answer, str) or not answer.strip():
        return 400, {"error": "bad_request"}
    from coreforged_mcp.cfmcp_gate import CHANGE_ANSWER_GATE, KIT_CARD_GATE, LISTED_ASK_GATE, REMOVE_KEY_GATE, REOPENED, SPEND_GATE
    from coreforged_mcp.cfmcp_business_folder import FOLDER_GATE
    if gate_name == FOLDER_GATE:  # a card for a business folder question, or the where control: the owner's own screen only
        return _folder_answer(answer, owner_screen, payload.get("name"), payload.get("folder"))
    if gate_name == CHANGE_ANSWER_GATE:
        return _change_answer(answer, owner_screen, payload.get("name"), kit_waits)
    if gate_name == LISTED_ASK_GATE:
        return _listed_ask_answer(answer, owner_screen, payload.get("name"), kit_waits)
    if gate_name == REOPENED and payload.get("name") is not None:  # the card's answer: the owner's own screen only, and only for the card shown now
        return _reopen_card_answer(payload.get("product"), answer, owner_screen, payload.get("name"), kit_waits)
    if gate_name == REOPENED:
        try:
            held = _kit_waiting(kit_waits, payload.get("product"), gate_name)
        except Exception:
            return 500, {"error": "server_error"}
        if held is not None:
            return 200, {"verdict": "not_yet", "assumption": held, "source": None, "restart": True}
        try:
            elsewhere = not owner_screen and _confirm_covers_consequential(payload.get("product"))
        except Exception:
            return 500, {"error": "server_error"}
        if elsewhere:  # a confirm that would count a consequential step is the owner's own screen's alone, card or no card
            return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
        return _confirm_answer(payload.get("product"), answer)
    if gate_name == REMOVE_KEY_GATE:
        return _removal_answer(answer, owner_screen, payload.get("name"))
    if gate_name == SPEND_GATE:
        return _spend_answer(answer, owner_screen, payload.get("name"))
    if gate_name == KIT_CARD_GATE:
        return _kit_card_answer(answer, owner_screen, payload.get("name"))
    if "product" in payload and not isinstance(payload["product"], str):  # one that tried to name a kit never falls back
        return 400, {"error": "bad_request"}
    owner = _gate_owner(gate_name, payload.get("product"))
    if owner is None:
        return 400, {"error": "bad_request"}
    gate, journey_path = owner
    import asyncio
    from coreforged_mcp.cfmcp_gate import (answer_from_buyer, asked_as, consequential_way, read_journey, resolve_page_path,
                                           waiting_on_question)
    try:
        held = _kit_waiting(kit_waits, payload.get("product"), gate_name)
        if held is not None:  # the copy the gateway runs isn't the installed one: the answer waits for the restart, its reads unrun
            return 200, {"verdict": "not_yet", "assumption": held, "source": None, "restart": True}
        state = read_journey(journey_path)
        waiting = waiting_on_question(gate, state)
        if waiting is not None:  # the gate's way follows a question not answered yet: the page asks that
            prompt = asked_as(next(iter(gate.asks.paths.values())))  # the question's own words, no remembered line
            return 200, {"verdict": waiting["verdict"], "assumption": prompt, "source": None,
                         "asking": waiting["asking"]}
        early = _early_sign_off(payload.get("product"), gate_name)  # a sign-off that can't count yet: said so, kept nowhere
        if early is not None:
            return 200, {"verdict": "refuse", "assumption": early, "source": None}
        path = resolve_page_path(gate, state)
        way = gate.paths.get(path)
        if way is not None and not owner_screen and consequential_way(way):  # the answer is the owner's, on their own screen
            return 200, {"verdict": "not_yet", "assumption": ANSWERED_ELSEWHERE_DRAFT, "source": None, "elsewhere": True}
        from coreforged_mcp.cfmcp_gate import ANSWERS_UNREADABLE_DRAFT, _answered_for_guard, _answered_guard_reason, _asks_text, acted_on_words
        if not owner_screen and getattr(gate, "question", False) and (_asks_text(gate) or getattr(gate, "chat_needs_ask_id", False) or _answered_for_guard(gate)):  # the owner's own words are theirs to write; so is a question the chat takes only against the card the owner was shown (the findings ledger: a seal is never taken back); and a change to an answer on record is the owner's own screen's alone, as on Your answers (an unreadable store counts as one)
            reason = _answered_guard_reason(gate)  # the two cases the menu has no button for (an answer that was acted on, a store that can't be read) say so in words of their own
            words = ANSWERS_UNREADABLE_DRAFT if reason == "unreadable" else acted_on_words(gate) if reason == "acted" else ANSWERED_ELSEWHERE_DRAFT  # while a yes stands, an acted-on stop_cloud names the menu's No (acted_on_words)
            return 200, {"verdict": "not_yet", "assumption": words, "source": None, "elsewhere": True}
        result = asyncio.run(answer_from_buyer(None, gate, path, journey_path, page_answer=answer))
    except Exception:
        return 500, {"error": "server_error"}
    return 200, {"verdict": result["verdict"], "assumption": result["assumption"], "source": result["source"]}


def _standing_fields(payload: dict | None) -> tuple[str, bool] | None:
    """The name and the state a switch asks for, from a body that is exactly {"name": <str>, "on": <true or false>},
    else None."""
    if payload is None or set(payload) != {"name", "on"}:
        return None
    name, on = payload["name"], payload["on"]
    return (name, on) if isinstance(name, str) and isinstance(on, bool) else None


def _standing_record(record: object) -> dict | None:
    """A product's standing yes as the page passes it on, {"on", "since", "by"}, or None for one a hook shouldn't have
    given: on that isn't True or False, or, when on, a since that isn't UTC to the second or a by that is neither the
    menu's nor the dialog's. Either may be None when on, as for a yes whose record couldn't be read back. Off has
    neither."""
    if not isinstance(record, dict) or not isinstance(record.get("on"), bool):
        return None
    if not record["on"]:
        why = record.get("why")
        return {"on": False, "since": None, "by": None, **({"why": why} if why in _OFF_WHY else {})}
    since, by = record.get("since"), record.get("by")
    if not (since is None or isinstance(since, str) and _SINCE.fullmatch(since)):
        return None
    if not (by is None or isinstance(by, str) and by in _STANDING_BY):
        return None
    return {"on": True, "since": since, "by": by}


def _standing_answer(name: str | None, record: dict | None, code: str | None, docked: object = None) -> dict:
    shown = record or {"on": None, "since": None, "by": None}
    return {"name": name, "on": shown["on"], "since": shown["since"], "by": shown["by"], "code": code,
            **({"docked": docked} if isinstance(docked, bool) else {})}


def _standing_outcome(name: str, answer: object) -> dict:
    """The switch hook's answer as the route gives it, or server_error with the state after unknown (on None) for
    anything it shouldn't have said: a state _standing_record refuses, or a code that isn't None or a short code. A
    refusal may leave the state unknown, with on, since and by all None; a yes done as asked never does."""
    if isinstance(answer, dict):
        record, code = _standing_record(answer), answer.get("code")
        if record is None and code is not None and all(answer.get(key) is None for key in ("on", "since", "by")):
            record = {"on": None, "since": None, "by": None}
        if record is not None and (code is None or isinstance(code, str) and _CODE.fullmatch(code)):
            return _standing_answer(name, record, code, answer.get("docked"))
    return _standing_answer(name, None, "server_error")


_KEY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_KEY_SERVICE = re.compile(r"[a-z][a-z0-9-]{0,63}")
_KEY_GRANT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
MAX_KEY_BYTES = 3000  # a key's size: a POST body holds MAX_BODY, with the name, the service and the JSON around the key


@dataclass(frozen=True)
class KeyRequest:
    """One key as the page's form sent it. The repr shows none of it, not the key and not the name beside it."""
    name: str = field(repr=False)
    service: str | None = field(repr=False)
    grant: str = field(repr=False)
    value: str = field(repr=False)
    replace_name: str | None = field(default=None, repr=False)


def _key_fields(payload: dict | None) -> KeyRequest | None:
    """A form's body as a KeyRequest, or None unless it is the four fields and nothing else, each of a shape the KeyRing's
    own add takes after it. The key has its ends trimmed, holds no NUL and is at most MAX_KEY_BYTES."""
    if payload is None or set(payload) - {"name", "service", "grant", "value", "replace_name"}:
        return None
    name, service, grant, value = (payload.get(k) for k in ("name", "service", "grant", "value"))
    if not (isinstance(name, str) and _KEY_NAME.fullmatch(name) and isinstance(grant, str) and _KEY_GRANT.fullmatch(grant)):
        return None
    if not (service is None or (isinstance(service, str) and (service == "" or _KEY_SERVICE.fullmatch(service)))):
        return None
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or "\x00" in value or len(value.encode("utf-8")) > MAX_KEY_BYTES:
        return None
    replace_name = payload.get("replace_name")
    if not (replace_name is None or (isinstance(replace_name, str) and (replace_name == "" or _KEY_NAME.fullmatch(replace_name)))):
        return None
    return KeyRequest(name, service or None, grant, value, replace_name or None)


_KEY_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _key_answer(code: str | None, name: str | None, restart_needed: bool = False, said: list | None = None,
                can_replace: bool = False) -> dict:
    """What POST /menu/key answers: the key's name when it is shaped like one, whether it was added, a code, and whether a
    restart picks it up; and, when the hook gave them, its lines for the owner's screen and whether the form may offer the
    replace. Never the key."""
    answer = {"name": name if isinstance(name, str) and _KEY_NAME.fullmatch(name) else None, "added": code is None,
              "code": code, "restart_needed": restart_needed and code is None}
    if said:
        answer["said"] = said
    if can_replace and code is not None:
        answer["can_replace"] = True
    return answer


def _said_lines(answer: object, value: object) -> list | None:
    """The lines a hook said for the owner's screen, when it said any: a short list of one-line words, each cut to a length,
    with the key taken out of them wherever one was quoted. None for a hook that said none."""
    lines = getattr(answer, "said", None)
    if not isinstance(lines, (list, tuple)):
        return None
    clean = []
    for line in lines[:8]:
        if not isinstance(line, str):
            continue
        text = _KEY_CONTROL.sub(" ", line)
        if isinstance(value, str) and value:
            text = text.replace(value, "[the value]")
        text = text.strip()[:400]
        if text:
            clean.append(text)
    return clean or None


def _add_elsewhere_lines(fields: KeyRequest) -> list:
    """What a page that is not the owner's own says in place of adding a key: where to add it. The name and the caller are
    shaped like names (_KEY_NAME, _KEY_GRANT) before they get here, and the key is never in it."""
    command = (f"coreforged-mcp keyring add {fields.name} --prompt --grant {fields.grant}"
               + (" --replace" if fields.replace_name else ""))
    return [WORDS["key_add_elsewhere_said"].format(command=command)]


def _key_outcome(name: str, answer: object, value: object = None) -> dict:
    if not isinstance(answer, dict):
        return _key_answer("not_added", name)
    said = _said_lines(answer, value)
    if answer.get("added") is True:
        return _key_answer(None, name, answer.get("restart_needed") is True, said)
    code = answer.get("code")
    return _key_answer(code if isinstance(code, str) and _CODE.fullmatch(code) else "not_added", name, False, said,
                       getattr(answer, "can_replace", False) is True)


def _default_grant() -> str:
    """The name the form offers for who may use a key: the caller the gateway runs as, else my-agent."""
    for variable in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        shown = os.environ.get(variable, "").strip()
        if _KEY_GRANT.fullmatch(shown):
            return shown
    return "my-agent"


def _bundled_plugins() -> set[str]:
    try:
        from coreforged_mcp.cfmcp_product_install import catalog
        return {product.plugin for product in catalog() if product.bundled} or {"keyring"}
    except Exception:
        return {"keyring"}


def _product_key(name: object) -> str | None:
    """The plugin's name of the product the buyer knows as ``name``, or None for a name that isn't a product's."""
    if not isinstance(name, str):
        return None
    try:
        from coreforged_mcp.cfmcp_product_install import catalog
        return next((product.plugin for product in catalog() if name in (product.name, product.plugin)), None)
    except Exception:
        return None


# --- What the menu knows of the client's tool list. ------------------------------------------------------------------------
# A product that docks while the gateway runs changes the tool list under a client that listed its tools before. The gateway
# tells the client, and a client that doesn't act on the notice needs one restart to see the product. What follows is kept
# for the process, which a restart ends, and not for a page: the buyer may open the menu again before they restart.
_brought_lock = threading.Lock()
_brought_in: dict[str, float] = {}  # a plugin's name -> when it docked in this process, in the order they docked
_client_has: set[str] = set()  # of those, the ones the client is known to have listed since


def note_brought_in(plugin: object) -> None:
    """``plugin`` docked in this process, so the client's tool list changed under it. The menu's own docks and its claims
    call this, and the gateway's docks may too. The KeyRing, which comes with the gateway, and a name that isn't a product's
    are ignored."""
    if not isinstance(plugin, str) or product_identity.identity_for(plugin) is None or plugin in _bundled_plugins():
        return
    with _brought_lock:
        _brought_in[plugin] = _clock()
        _client_has.discard(plugin)


def note_taken_out(plugin: object) -> None:
    """``plugin`` undocked in this process: nothing waits for a restart on its account."""
    if isinstance(plugin, str):
        with _brought_lock:
            _brought_in.pop(plugin, None)
            _client_has.discard(plugin)


def note_client_listed(plugins: object = None) -> None:
    """The client asked for its tool list after the products named docked (every product brought in, with none named): it
    acts on the gateway's notice, so they need no restart."""
    with _brought_lock:
        named = set(_brought_in) if plugins is None else {one for one in plugins if one in _brought_in}
        _client_has.update(named)


def reset_brought_in() -> None:
    """Forget every product brought in: for the gateway as it stops, and for tests."""
    with _brought_lock:
        _brought_in.clear()
        _client_has.clear()


def restart_summary(at_start: tuple[str, ...] | list[str] = ()) -> dict | None:
    """What a restart is for, or None when it is for nothing: {"needed": whether any product still waits for one,
    "products": the names of those that do, or, when none does, of those the client already has}. A product waits for a
    restart when it docked in this process and the client hasn't listed its tools since, and also when the next start will
    dock it and this process hasn't: ``at_start`` names those, by plugin, in the product table's order (the page works them
    out from the standing yes's list and the products list)."""
    with _brought_lock:
        waiting = [one for one in _brought_in if one not in _client_has]
        listed = [one for one in _brought_in if one in _client_has]
    waiting += [one for one in at_start if one not in waiting and one not in listed and product_identity.identity_for(one)]
    shown = waiting or listed
    if not shown:
        return None
    return {"needed": bool(waiting), "products": [product_identity.identity_for(one).name for one in shown]}


# A product that keeps its journey, and so its progress page, in a folder other than its plugin's name.
_PROGRESS_FOLDER = {"digital-analytics": "dam"}


def _progress_path(plugin: object) -> str | None:
    """The file of a product's progress page, ~/.coreforged/<folder>/progress.html (the folder is the plugin's name, or the one its product
    keeps its journey in), when the product is one in the product table and the file is there: a real file whose real path is that very
    path, so a link at progress.html, or for the folder, that leads anywhere else is no page. Nothing else has a path."""
    if not (isinstance(plugin, str) and _PLUGIN_NAME.fullmatch(plugin) and product_identity.identity_for(plugin)):
        return None
    try:
        from coreforged_mcp import cfmcp_identity
        base = os.path.realpath(cfmcp_identity.COREFORGED_DIR)
        wanted = os.path.join(base, _PROGRESS_FOLDER.get(plugin, plugin), "progress.html")
        path = os.path.realpath(wanted)
        return path if os.path.normcase(path) == os.path.normcase(wanted) and os.path.isfile(path) else None
    except (OSError, ValueError):
        return None


# What the KeyRing's add refuses with, as the codes the form words. Any other reason is not_added.
_KEY_CODES = {"already_on_ring": "exists", "was_removed": "was_removed", "bad_name": "bad_name", "bad_grant": "bad_grant",
              "bad_service": "bad_service", "bad_value": "bad_value", "bad_description": "bad_name",
              "value_rejected": "bad_value", "value_is_a_name": "bad_value", "value_too_long": "bad_value"}


class _KeyHookAnswer(dict):
    """The add_key hook's answer: the plain dict it is to everyone, that also carries, as attributes and never as fields, the
    lines the KeyRing said for the owner's screen and whether the form may offer the replace."""
    said = None
    can_replace = False


def _keyring_intake():
    """The KeyRing's intake module with its add_secret, where the KeyRing is docked in this process or its folder is beside
    this module (the folder is put on the path, as docking does); None when it can't be had."""
    import sys
    for attempt in (0, 1):
        try:
            import cfkr_intake
            return cfkr_intake if callable(getattr(cfkr_intake, "add_secret", None)) else None
        except ImportError:
            folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring")
            if attempt or not os.path.isdir(folder):
                return None
            if folder not in sys.path:
                sys.path.append(folder)
    return None


def keyring_add_key(request: object) -> dict:
    """The add_key hook for a page that runs where the KeyRing does: the KeyRing's own paste of a key (add_pasted_key, which has
    the steps and the words `keyring add` has), with its answer cut to a code. It returns {"added", "code", "restart_needed"},
    and, as attributes of that dict, the lines the KeyRing said for the owner's screen and whether the replace may be offered;
    never an exception's text. A KeyRing that has only add_secret is asked that. A page where the KeyRing can't be had answers
    no_session, and nothing is stored."""
    intake = _keyring_intake()
    if intake is None:
        return {"added": False, "code": "no_session", "restart_needed": False}
    paste = getattr(intake, "add_pasted_key", None)
    try:
        if callable(paste):
            result = paste(request.name, request.value, service=request.service, grant=request.grant,
                           replace_name=getattr(request, "replace_name", None))
        else:
            result = intake.add_secret(request.name, request.value, service=request.service, grant=request.grant)
    except Exception:  # its text can quote the key
        return {"added": False, "code": "not_added", "restart_needed": False}
    stored = getattr(result, "ok", False) is True
    answer = _KeyHookAnswer(added=stored, code=None if stored else _KEY_CODES.get(getattr(result, "reason", None), "not_added"),
                            restart_needed=False)
    lines = getattr(result, "lines", None)
    if isinstance(lines, list):
        answer.said = lines
    answer.can_replace = getattr(result, "can_replace", False) is True
    return answer


SPENT_ADDRESS = ("This menu address works only once, and it has already been used. That way only the browser that "
                 "opened your menu can change your product switches. If your menu still works in another tab, use "
                 "that one. If not, go back to Claude and say: Open my CoreForged menu.")
_SPENT_PAGE = (
    "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
    f"<title>{html.escape(WORDS['title'])}</title>\n</head>\n<body>\n<p>{html.escape(SPENT_ADDRESS)}</p>\n</body>\n</html>\n"
).encode("utf-8")


def _page_files(base: str) -> dict[str, tuple[bytes, str]]:
    """The page's files as this page serves them, by route: the HTML with WORDS and its own path filled in, and the
    script with WORDS put before it. A placeholder that WORDS doesn't name raises KeyError here, before anything is
    served."""
    def read(name: str) -> str:
        with open(os.path.join(PAGE_FOLDER, name), encoding="utf-8") as f:
            return f.read()

    values = {**WORDS, "base": base}
    page = _PLACEHOLDER.sub(lambda m: html.escape(values[m.group(1)]), read("index.html")).encode("utf-8")
    script = f"const WORDS = {json.dumps(WORDS)};\n{read('app.js')}".encode("utf-8")
    return {"": (page, "text/html; charset=utf-8"), "/": (page, "text/html; charset=utf-8"),
            "/app.js": (script, "text/javascript; charset=utf-8"),
            "/app.css": ((read("app.css") + "\n" + product_identity.css()).encode("utf-8"), "text/css; charset=utf-8")}


class _Page:
    """One page: its server, its state and its limits. The state changes only under the lock."""

    def __init__(self, pipeline: Pipeline | None, list_products: ListProducts | None,
                 email_status: EmailStatus | None, update_email: UpdateEmail | None,
                 lifetime_s: float, tries: int, grace_s: float,
                 dock_product: DockProduct | None = None, undock_product: DockProduct | None = None,
                 standing_yes: StandingYes | None = None, switch_standing_yes: SwitchStandingYes | None = None,
                 add_key: AddKey | None = None, claimed_products: ClaimedProducts | None = None,
                 expect: tuple[str, ...] = (), kit_waits=None):
        self._pipeline = pipeline or _no_pipeline
        self._list_products = list_products or _no_products
        self._email_status = email_status or _no_email_status
        self._update_email = update_email or _no_email_update
        self._dock_hooks = {"/dock": dock_product, "/undock": undock_product}
        self._standing_yes = standing_yes
        self._switch_standing_yes = switch_standing_yes
        self._add_key = add_key
        self._claimed_products = claimed_products
        self._expect = tuple(expect)  # the plugins' names of the products a caller opened the menu for
        self._key_busy = False  # a key is being added
        self.extras = menu_extras.Extras()  # the install and the seed import: the owner's own page only (extras_answer)
        self._visit: list[dict] = []  # the products finished since the page opened, in order: {"name", "key", "docked"}
        self._result: dict | None = None  # the last claim's result, shown while the page is in done
        self._before: set[str] | None = None  # the plugins claimed when the running claim began; None when nothing says
        self._waiting: list[dict] = []  # the installed products no licence is claimed for when the running claim began
        self.kit_waits = kit_waits  # what a kit's gate answer waits with while its running copy isn't the installed one (_gate_answer)
        self._hooks = (pipeline, list_products, email_status, update_email, dock_product, undock_product, standing_yes,
                       switch_standing_yes, add_key, claimed_products, kit_waits)  # as passed, so open_page can tell a call that passes others (_same_hooks)
        self._grace_s = grace_s
        self.token = secrets.token_urlsafe(32)  # the page's address: a key that works once
        self._token = self.token.encode("ascii")
        self._addresses = {self._token: [False, False, False]}  # by token: [spent, held by a reply, made for a launch]
        self._reply_address = self._token  # the address the replies carry: the page's own until a reply needs another
        self._private_address: bytes | None = None  # the address a later launch is given, which no reply holds
        self._private_at = 0.0  # when that address was first launched, on _clock
        self._launched = False  # whether the browser has been launched on this page
        self._owner_screen = False  # whether the cookie in force came from a visit by an address made for a launch that no reply held
        self._session = secrets.token_urlsafe(32).encode("ascii")  # what the cookie carries; each spend of an address mints a new one
        self.files = _page_files(PAGE_PATH)
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self.state = "ready"
        self.tries_left = tries
        self.product: str | None = None
        self._steps = dict.fromkeys(STEP_IDS, "pending")
        self._notes: dict[str, str | None] = dict.fromkeys(STEP_IDS)
        self._notices: list[str] = []
        self._notice_counts: dict[str, int] = {}  # the {n} of each notice that carries one
        self._notice_fills: dict[str, dict[str, str]] = {}  # the named fills of each notice in FILLED_NOTICES
        self._masked: str | None = None
        # The sentence kit_refused shows, from the claim that ended in it. Not _refusal: that is the page's own method.
        self._kit_refusal: str | None = None
        self._try = 0
        self._try_open = False
        self._claim_email: str | None = None
        self._email_busy = False
        self._docking = False  # a dock, an undock or a standing yes's switch runs
        self._stopped = False
        self._asked_at: float | None = None  # when a tab last asked for its status, on _clock
        self._launched_at: float | None = None  # when the launch the browser took, or may yet take, began
        self._reload = False  # a tab's next ask is told to reload
        self._deadline = _clock() + lifetime_s
        self._expires = datetime.now(timezone.utc) + timedelta(seconds=lifetime_s)
        self._full_deadline, self._full_expires = self._deadline, self._expires  # what a finished page goes back to (again)
        self._server = _Server(self)
        self.port = self._server.server_address[1]
        self.host = f"{LOOPBACK}:{self.port}"
        self.cookie_name = f"cfmcp_menu_{self.port}"  # the port keeps one page's cookie from standing in for another's
        self.origin = f"http://{self.host}"
        self.url = f"{self.origin}/{self.token}"
        threading.Thread(target=self._server.serve_forever, args=(_SERVE_POLL_S,), name="coreforged-welcome-page",
                         daemon=True).start()
        threading.Thread(target=self._watch, name="coreforged-welcome-page-timer", daemon=True).start()
        log.info("The CoreForged menu started on %s:%d. It stops by %s at the latest.", LOOPBACK, self.port,
                 _iso(self._expires))

    def route(self, path: str) -> str | None:
        """The route under the page's own path ("" for the page itself, "/status" and so on), or None for a path that
        isn't under it. The path holds no secret: the cookie is the key."""
        if not path.startswith("/"):
            return None
        segment, slash, rest = path[1:].partition("/")
        return slash + rest if segment == _PAGE_SEGMENT else None

    def has_cookie(self, cookies: list[str]) -> bool:
        """Whether a request carries this page's cookie with the right value. Each value presented is compared in constant time."""
        carried = False
        for header in cookies:
            for pair in header.split(";"):
                name, _, value = pair.strip().partition("=")
                if name == self.cookie_name and hmac.compare_digest(value.encode("latin-1", "replace"), self._session):
                    carried = True
        return carried

    def enter(self, path: str) -> tuple[str, bytes | None] | None:
        """What the page makes of a GET whose path is /<token> or /<token>/ for an address it made, else None. The first
        visit spends the address: ("spend", the cookie's new value), and the browser is given that cookie and sent on. The
        value is minted in the hold that spends the address, and the one before it stops working at that moment. A spent
        address is never taken again, whatever the visit carries: it is told to open the menu again ("spent", None)."""
        if not path.startswith("/"):
            return None
        segment, _, rest = path[1:].partition("/")
        if rest:
            return None
        presented = segment.encode("latin-1", "replace")
        with self._lock:
            known = None
            for address in self._addresses:  # every one is compared, so the time says nothing of which matched
                if hmac.compare_digest(presented, address):
                    known = address
            if known is None:
                return None
            if not self._addresses[known][0]:
                self._addresses[known][0] = True
                self._session = secrets.token_urlsafe(32).encode("ascii")
                self._owner_screen = bool(self._addresses[known][2]) and not self._addresses[known][1]
                if self._addresses[known][2]:  # the browser arrived by an address made for a launch: the ones replies hold die
                    self._retire_replied()
                return "spend", self._session
        return "spent", None

    def cookie_header(self, value: bytes) -> str:
        """The Set-Cookie value that gives a browser this page's cookie, ``value`` being the one the spend minted: HttpOnly,
        SameSite=Lax (set, so the browser doesn't choose), scoped to the page's own path, and lasting no longer than the page
        does. Lax lets a link clicked in a web page reach the menu; a press is a POST, which Lax never sends from another
        site, and the Origin check stays."""
        with self._lock:
            left = max(1, int(self._deadline - _clock()))
        return f"{self.cookie_name}={value.decode('ascii')}; Max-Age={left}; Path={PAGE_PATH}; HttpOnly; SameSite=Lax"

    def _mint(self, launch: bool = False) -> bytes:
        """A new address, unspent and held by no reply (``launch``: made for a browser launch). The oldest of the others is
        dropped when there are more than MAX_ADDRESSES, but never the page's own, the one replies carry, or the one a launch
        is waiting on: a browser may be arriving by it. Runs under the lock."""
        fresh = secrets.token_urlsafe(32).encode("ascii")
        self._addresses[fresh] = [False, False, launch]
        live = {self._token, fresh, self._reply_address, self._private_address}
        while len(self._addresses) > MAX_ADDRESSES:
            del self._addresses[next(a for a in self._addresses if a not in live)]
        return fresh

    def _retire_replied(self) -> None:
        """Every address a reply holds that is still unspent is spent, with no cookie given: the browser arrived by another.
        Runs under the lock."""
        for flags in self._addresses.values():
            if flags[1]:
                flags[0] = True

    def launch_address(self) -> str:
        """The address the browser is launched with. Every launch, the first too, is given one that no reply has held, the same one
        again until it is spent: an address a reply carries can't be raced for, a visit by this one is the buyer's own screen
        (owner_screen), and a call that asks again mints no more. When the browser first arrives by such an address, the ones
        replies hold die (enter)."""
        with self._lock:
            self._launched = True
            kept = self._addresses.get(self._private_address)
            if kept is None or kept[0] or kept[1]:
                self._private_address = self._mint(launch=True)
                self._private_at = _clock()
            return f"{self.origin}/{self._private_address.decode('ascii')}"

    def reply_address(self, took: bool) -> str:
        """The address a reply carries. The page's own, as before, while the browser has the menu open or will spend it
        (``took``). When no browser took the launch, or the last launch's address is still unspent after OPENING_S and no tab is
        open (webbrowser says a launch started, not that the buyer's browser arrived), and the address the replies carry is
        spent, an unspent one instead, the buyer's way back in, and the same one again until it is spent, so calls mint no more.
        While a tab is open a reply carries no new address: whoever holds the reply could spend it, rotate the cookie and push
        that tab out. An address that has gone into a reply is never launched later."""
        with self._lock:
            held = self._addresses.get(self._reply_address)
            private = self._addresses.get(self._private_address)
            now = _clock()
            tab_open = self._asked_at is not None and now - self._asked_at <= TAB_OPEN_S  # find_a_tab's own test of an open tab
            lost = private is not None and not private[0] and now - self._private_at > OPENING_S and not tab_open
            if held is None or ((not took or lost) and held[0]):
                self._reply_address = self._mint()
            self._addresses[self._reply_address][1] = True
            return f"{self.origin}/{self._reply_address.decode('ascii')}"

    def owner_screen(self) -> bool:
        """Whether the cookie now in force was given to a visit by an address the gateway launched in the buyer's browser and no
        reply ever held. It is set only where an address is spent, from what the page itself made: nothing a request carries sets
        it, and the next spend of any address replaces it."""
        with self._lock:
            return self._owns_the_screen()

    def _owns_the_screen(self) -> bool:
        """The word owner_screen gives. Runs under the lock."""
        return self._owner_screen

    def summary(self, handed: bool = False) -> dict | None:
        """The page as {"url", "expires_at", "state", "tries_left"}. ``handed`` says the caller passes the page's own address on,
        so it is held by a reply from now on and the browser's arrival by a launch's address retires it."""
        with self._lock:
            self._expire_if_due()
            if self._stopped:
                return None
            if handed:
                self._addresses[self._token][1] = True
            return {"url": self.url, "expires_at": _iso(self._expires), "state": self.state,
                    "tries_left": self.tries_left}

    def status(self, tab: bool | str = False) -> dict:
        """What GET /status answers. ``tab`` says the ask is a tab's own (it carries the TAB_HEADER): it is noted as a
        tab having the page open, and only its answer takes a waiting reload, once. Any other ask is told no reload."""
        email = self._email_block()
        with self._lock:
            self._expire_if_due()
            reload = False
            if tab is True:  # a visible tab; a hidden one (TAB_HIDDEN) is noted nowhere and takes no reload
                self._asked_at, reload, self._reload = _clock(), self._reload, False
            answer = {
                "state": self.state,
                "steps": [{"id": step, "label": WORDS["step_" + step], "status": self._steps[step],
                           "note": WORDS[self._notes[step]] if self._notes[step] else None} for step in STEP_IDS],
                "message": self._message(),
                "notices": [self._notice_sentence(key) for key in self._notices],
                "tries_left": self.tries_left,
                "expires_at": _iso(self._expires),
                "product": self.product,
                "email": email,
                "reload": reload,
            }
            if self._visit:
                answer["claimed"] = [dict(entry) for entry in self._visit]
            _list_waiting(self._owner_screen)  # every question the owner can answer now has its card, asked through the gate tool or not
            asks = _page_asks(self._owner_screen)  # the cards for the owner's own answers, on their own page only
            if asks:
                answer["asks"] = asks
            answers = _page_answers(self._owner_screen)  # the answered questions the owner can change, on their own page only
            if answers:
                answer["answers"] = answers
            checked = _page_log(self._owner_screen)  # the owner's log, checked, on their own page only
            if checked:
                answer["log"] = checked
            if self._owner_screen:  # install and import-seeds, and the counts waiting: the owner's own page only
                answer["extras"] = self.extras.offer()
                row = _page_folder()  # "Your business folder": each recorded folder, on the owner's own page only
                if row is not None:
                    answer["folder"] = row
            if self.state == "done" and self._result is not None:
                answer["result"] = dict(self._result)
            return answer

    def products(self) -> tuple[int, dict]:
        try:
            found = self._list_products()
        except Exception:
            return 500, {"error": "server_error"}
        if not isinstance(found, list):
            return 500, {"error": "server_error"}
        answer = {"products": [{key: item.get(key) if isinstance(item.get(key), kind) else None
                                for key, kind in _PRODUCT_FIELDS.items()}
                               for item in found if isinstance(item, dict)]}
        if all(self._dock_hooks.values()):  # only then does the page offer Dock and Undock
            answer["can_dock"] = True
        standing = self._standing()
        if standing:
            answer["standing"] = standing
            if self._switch_standing_yes is not None:  # only then does the page offer the switches
                answer["can_switch"] = True
        if self._add_key is not None:  # only then does the page offer the Add a key form
            answer["can_add_key"] = True
            answer["key_defaults"] = {"grant": _default_grant()}
            if self._owner_screen:  # only the owner's own page adds or replaces a key; any other says where to
                answer["key_here"] = True
        claimed = self._claimed_set(standing)
        waiting = self._waiting_for(answer["products"], claimed)
        if waiting:
            answer["waiting"] = waiting
        at_start = self._docks_at_the_next_start(answer["products"], standing)
        bundle = self._bundle(answer["products"], claimed, at_start)
        if bundle:
            answer["bundle"] = bundle
        restart = restart_summary(at_start)
        if restart:
            answer["restart"] = restart
        return 200, answer

    def _standing(self) -> dict:
        """The standing yes of each product the standing_yes hook names, by plugin name, asked afresh for each answer
        of GET /products: each as _standing_record passes it on, and none whose name isn't shaped like a plugin's or
        whose record it refuses. Nothing without the hook, or when the hook fails or answers what it shouldn't."""
        if self._standing_yes is None:
            return {}
        try:
            found = self._standing_yes()
        except Exception:  # its text can name a path, so it goes nowhere
            return {}
        if not isinstance(found, dict):
            return {}
        shown = {name: _standing_record(record) for name, record in found.items()
                 if isinstance(name, str) and _PLUGIN_NAME.fullmatch(name)}
        return {name: record for name, record in shown.items() if record is not None}

    def claim(self, raw_shard: str, raw_email: str | None, confirm_email: bool) -> tuple[int, dict]:
        with self._lock:
            refusal = self._refusal(_ENDED, docking_too=True)
            if refusal:
                return refusal
            self._steps = dict.fromkeys(STEP_IDS, "pending")
            self._notes = dict.fromkeys(STEP_IDS)
            self._notices, self._masked, self.product, self._kit_refusal = [], None, None, None
            self._notice_counts, self._notice_fills = {}, {}
            shard = _shard(raw_shard)
            if shard is None:
                self._stop_in("wrong_shard")
                return 400, {"error": "wrong_shard", "state": self.state}
            email = None if raw_email is None else _email(raw_email)
            if raw_email is not None and email is None:
                self.state = "wrong_email"
                return 400, {"error": "wrong_email", "state": self.state}
            self._try += 1
            self._try_open, self._claim_email, self.state = True, email, "sending"
            steps = Steps(self, self._try)
        request = ClaimRequest(shard=shard, email=email, confirm_email=confirm_email)
        threading.Thread(target=self._run, args=(request, steps), name="coreforged-welcome-claim",
                         daemon=True).start()
        return 202, {"state": "sending"}

    def update_email(self, raw_email: str, confirm_email: bool) -> tuple[int, dict]:
        """Replace the email on file through the hook, in the request's thread. It never takes a try and never changes
        the claim's state."""
        with self._lock:
            refusal = self._refusal(("expired", "too_many_tries"))
            if refusal:
                return refusal
            email = _email(raw_email)
            if email is None:
                return 400, _email_answer("wrong_email", None)
            self._email_busy = True
        try:
            answer = self._update_email(email, confirm_email)
        except Exception:  # its text can quote the email, so it goes nowhere
            answer = None
        finally:
            with self._lock:
                self._email_busy = False
        state, masked = _email_outcome(answer, email)
        return (400 if state == "wrong_email" else 200), _email_answer(state, masked)

    def change_docking(self, route: str, name: str) -> tuple[int, dict]:
        """Dock or undock (``route`` /dock or /undock) the product ``name`` through its hook, in the request's thread.
        410 once the page has ended, as for a claim, and 409 while a claim, an email update or another dock or undock
        runs. It never takes a try and never changes the claim's state. Without the hook the code is no_session, and a
        name not shaped like a plugin's is unknown_product, unechoed; neither reaches a hook."""
        with self._lock:
            refusal = self._refusal(_ENDED, docking_too=True)
            if refusal:
                return refusal
            hook, shaped = self._dock_hooks[route], bool(_PLUGIN_NAME.fullmatch(name))
            if hook is None or not shaped:
                code = "no_session" if hook is None else "unknown_product"
                return 200, _dock_answer(name if shaped else None, None, code, False)
            self._docking = True
        try:
            answer = hook(name)
        except Exception:  # its text can name a path, so it goes nowhere
            answer = None
        finally:
            with self._lock:
                self._docking = False
        outcome = _dock_outcome(name, answer)
        if outcome.get("code") is None and outcome.get("docked") is True and route == "/dock":
            note_brought_in(name)  # the client's tool list changed under it
        elif outcome.get("code") is None and outcome.get("docked") is False and route == "/undock":
            note_taken_out(name)
        return 200, outcome

    def switch_standing_yes(self, name: str, on: bool) -> tuple[int, dict]:
        """Turn the user's standing yes for the product ``name`` on or off (``on``) through the switch_standing_yes
        hook, in the request's thread: the hook can wait for the file's lock, and never on an event loop. Its gates are
        Dock's: 410 once the page has ended, 409 while a claim, an email update, a dock, an undock or another switch
        runs, never a try taken, and the claim's state unchanged. Without the hook (the command line's page) the code is
        no_session and nothing is written, and a name not shaped like a plugin's is unknown_product, unechoed; neither
        reaches a hook."""
        with self._lock:
            refusal = self._refusal(_ENDED, docking_too=True)
            if refusal:
                return refusal
            hook, shaped = self._switch_standing_yes, bool(_PLUGIN_NAME.fullmatch(name))
            if hook is None or not shaped:
                code = "no_session" if hook is None else "unknown_product"
                return 200, _standing_answer(name if shaped else None, None, code)
            if on and not self._owns_the_screen():  # turning a standing yes on uses a key: only the owner's own screen does it
                _log_owner("standing switch on, from a page that isn't the owner's own", "refused", name)
                return 200, _standing_answer(name, None, "elsewhere")
            self._docking = True
        try:
            answer = hook(name, on)
            _log_owner("standing switch " + ("on" if on else "off"), "answered", name)
        except Exception:  # its text can name a path, so it goes nowhere
            answer = None
        finally:
            with self._lock:
                self._docking = False
        return 200, _standing_outcome(name, answer)

    def find_a_tab(self) -> str | None:
        """For an open that wants the browser, decided under the lock, so that opens side by side agree. REFRESHED when
        a tab asked within TAB_OPEN_S, and its next ask is told to reload. OPENING when a launch began within OPENING_S
        and no tab has asked since. Otherwise None: the caller launches, and the launch is noted now, so an open beside
        this one finds the page opening. The tab that launch opens loads afresh, so no reload waits for it."""
        with self._lock:
            if self._stopped or self.state in _ENDED:  # a finished page's tab can't use it again, so it never counts
                return None
            now = _clock()
            if self._asked_at is not None and now - self._asked_at <= TAB_OPEN_S:
                self._reload = True
                return REFRESHED
            if (self._launched_at is not None and now - self._launched_at <= OPENING_S
                    and (self._asked_at is None or self._asked_at < self._launched_at)):
                return OPENING
            self._launched_at, self._reload = now, False
            return None

    def launched(self, taken: bool) -> None:
        """The launch find_a_tab noted has been answered. One the browser didn't take (it said no, it failed, or it
        wasn't tried) is forgotten, so the next open tries again."""
        if not taken:
            with self._lock:
                self._launched_at = None

    def stop(self, reason: str) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._end_try()
            self._changed.notify_all()
            # Logged under the lock, so no caller can find the page gone before the line that says so is written.
            log.info("The CoreForged menu stopped (%s).", reason)
        self._server.shutdown()
        self._server.server_close()
        self.extras.close()  # the scratch copies of any counts go with the page

    # --- What a pipeline's Steps call, each for its own try. ---

    def _step(self, number: int, step_id: str, status: str, note: str | None) -> None:
        with self._lock:
            if not self._is_open(number):
                return
            self._steps[step_id], self._notes[step_id] = status, note
            if status == "running" and step_id in _STEP_STATE:
                self.state = _STEP_STATE[step_id]

    def _phase(self, number: int, state: str) -> None:
        with self._lock:
            if self._is_open(number):
                self.state = state

    def _notice(self, number: int, key: str, n: int | None = None, fills: dict[str, str] | None = None) -> None:
        with self._lock:
            if self._is_open(number) and key not in self._notices:
                self._notices.append(key)
                if n is not None:
                    self._notice_counts[key] = n
                if fills is not None:
                    self._notice_fills[key] = dict(fills)

    def _notice_sentence(self, key: str) -> str:
        """The sentence of notice ``key`` as the page shows it: its words, with its count and its fills in."""
        fills = dict(self._notice_fills.get(key, {}))
        if key in self._notice_counts:
            fills["n"] = self._notice_counts[key]
        return WORDS[key].format(**fills) if fills else WORDS[key]

    def _fail(self, number: int, state: str, masked: str | None, refusal: str | None = None) -> None:
        with self._lock:
            if not self._is_open(number):
                return
            if masked is not None and self._claim_email and masked.strip().lower() == self._claim_email.lower():
                raise ValueError("the masked email is the email itself")
            self._end_try()
            self._masked = masked
            self._kit_refusal = refusal
            self._stop_in(state)

    def _finish(self, number: int, product: str | None) -> None:
        with self._lock:
            if not self._is_open(number):
                return
            self._end_try()
            self.product = product or None
            if self._steps["next"] in ("pending", "running"):
                self._steps["next"] = "done"
            self.state = "done"
            self._note_the_result()
            if not (self._result and self._result["waiting"]):  # a product still waits for its code: the page stays up
                self._close_soon()

    def _ended(self, number: int) -> bool:
        with self._lock:
            return not self._is_open(number)

    # --- The rest runs under the lock unless it says otherwise. ---

    def _run(self, request: ClaimRequest, steps: Steps) -> None:
        """The pipeline, in its own thread. A try it leaves open, because it raised or returned without finishing,
        ends in server_error."""
        try:
            self._note_what_is_claimed(steps._number)
            self._pipeline(request, steps)
        except Exception:  # its text can quote the shard or the email, so it is neither logged nor shown
            pass
        finally:
            self._fail(steps._number, "server_error", None)  # ignored once the try has ended

    def _watch(self) -> None:
        """Stop the server at the deadline, which a finished claim or the last try moves closer. Runs unlocked."""
        with self._lock:
            while not self._stopped and _clock() < self._deadline:
                self._changed.wait(self._deadline - _clock())
            if self._stopped:
                return
            self._expire_if_due()
            reason = {"done": "a claim finished", "too_many_tries": "too many tries"}.get(self.state,
                                                                                         "its time was up")
        self.stop(reason)

    def _email_block(self) -> dict:
        """The email on file's status, from the hook, as the page shows it. Runs unlocked."""
        try:
            answer = self._email_status()
        except Exception:
            return dict(_NO_EMAIL)
        if not isinstance(answer, dict):
            return dict(_NO_EMAIL)
        masked = answer.get("masked")
        return {"present": answer.get("present") is True, "masked": masked if isinstance(masked, str) else None,
                "can_store": answer.get("can_store") is True}

    def _refusal(self, ended: tuple[str, ...], docking_too: bool = False) -> tuple[int, dict] | None:
        """410 once the page has ended, 409 while a claim or an email update runs, and with ``docking_too`` while a
        dock, an undock or a standing yes's switch runs, otherwise None."""
        self._expire_if_due()
        if self._stopped or self.state in ended:
            return 410, {"error": "ended", "state": self.state}
        if self.state in RUNNING or self._email_busy or (docking_too and self._docking):
            return 409, {"error": "busy", "state": self.state}
        return None

    def again(self) -> tuple[int, dict]:
        """Take a finished page back to ready, for another code: its steps, notices and result clear, its tries stay as they
        are, and its deadline goes back to what its lifetime allows, never less than the grace. 410 once the page has ended
        for good, and 409 while a claim, an email update or a dock runs. A page that is ready, or stopped short of done by a
        refusal, is left as it is."""
        with self._lock:
            refusal = self._refusal(("expired", "too_many_tries"), docking_too=True)
            if refusal:
                return refusal
            if _clock() >= self._deadline:  # a finished page past its time is ended, though its server hasn't stopped yet
                return 410, {"error": "ended", "state": self.state}
            if self.state == "done":
                self._steps, self._notes = dict.fromkeys(STEP_IDS, "pending"), dict.fromkeys(STEP_IDS)
                self._notices, self._masked, self.product, self._kit_refusal = [], None, None, None
                self._notice_counts, self._notice_fills, self._result, self.state = {}, {}, None, "ready"
                self._deadline = max(self._full_deadline, _clock() + self._grace_s)
                self._expires = max(self._full_expires, datetime.now(timezone.utc) + timedelta(seconds=self._grace_s))
                self._changed.notify_all()
            return 200, {"state": self.state}

    def add_key(self, fields: KeyRequest) -> tuple[int, dict]:
        """Add a key through the add_key hook, in the request's thread. 410 once the page has ended, 409 while a claim, an
        email update or another key runs. It never takes a try and never changes the claim's state. Without the hook the
        code is no_session, and nothing is stored. Only the owner's own page adds or replaces a key: on any other the code is
        add_elsewhere, and nothing is stored. Nothing of the key reaches a log, an answer or an exception's text."""
        with self._lock:
            refusal = self._refusal(("expired", "too_many_tries"))
            if refusal:
                return refusal
            if _clock() >= self._deadline:  # a finished page past its time is ended, though its server hasn't stopped yet
                return 410, {"error": "ended", "state": self.state}
            if self._key_busy:
                return 409, {"error": "busy", "state": self.state}
            hook = self._add_key
            if hook is None:
                return 200, _key_answer("no_session", fields.name)
            if not self._owns_the_screen():  # a key is added or replaced only on the page opened in the owner's own browser
                return 200, _key_answer("add_elsewhere", fields.name, said=_add_elsewhere_lines(fields))
            self._key_busy = True
        try:
            answer = hook(fields)
        except Exception:  # its text can quote the key, so it goes nowhere
            answer = None
        finally:
            with self._lock:
                self._key_busy = False
        return 200, _key_outcome(fields.name, answer, fields.value)

    def extras_answer(self, route: str, raw: bytes) -> tuple[int, dict]:
        """POST /extras/count, /extras/confirm and /extras/cancel: the owner's install of a kit and import of seeds (cfmcp_menu_extras). First, as for a card:
        only the owner's own page hears anything, and on any other the answer is ANSWERED_ELSEWHERE_DRAFT, with the body unparsed and nothing written. Then
        its gates are Dock's: 410 once the page has ended, 409 while a claim, an email update, a dock or another extra runs. It never takes a try."""
        with self._lock:
            if not self._owner_screen:
                return 200, _extras_elsewhere()
            refusal = self._refusal(("expired", "too_many_tries"), docking_too=True)
            if refusal:
                return refusal
            if _clock() >= self._deadline:  # a finished page past its time is ended, though its server hasn't stopped yet
                return 410, {"error": "ended", "state": self.state}
            self._docking = True  # a change to the products runs: no claim, dock or other extra beside it
        try:
            return self.extras.take(route, _json_object(raw))
        except Exception:  # its text can name a path, so it goes nowhere
            return 500, {"error": "server_error"}
        finally:
            with self._lock:
                self._docking = False

    def open_progress(self, name: str) -> tuple[int, dict]:
        """Open a product's progress page in the buyer's browser, by the launch the menu itself took: the file is
        ~/.coreforged/<plugin>/progress.html for a plugin in the product table, and nothing else is ever opened. 410 once the
        page has ended and 409 while a claim runs. It never takes a try, and it answers codes, never a path."""
        with self._lock:
            refusal = self._refusal(("expired", "too_many_tries"))
            if refusal:
                return refusal
        path = _progress_path(name)
        if path is None:
            return 200, {"name": name if _PLUGIN_NAME.fullmatch(name) else None, "opened": False, "code": "no_page"}
        from pathlib import Path
        opened = _open_browser(Path(path).as_uri(), True)
        return 200, {"name": name, "opened": opened is True, "code": None if opened is True else "not_opened"}

    def _docks_at_the_next_start(self, rows: list, standing: dict) -> list[str]:
        """The products the next start will dock that this process hasn't, by plugin, in the products list's order: each the
        standing yes shows on (a licence is claimed for it and the buyer hasn't turned it off), installed here as the buyer's
        own (source user), and not docked now (status available: one that failed, is blocked or isn't installed docks
        nothing). A start docks the KeyRing and each of these, so the one restart brings them in too."""
        on = {name for name, record in standing.items() if isinstance(record, dict) and record.get("on") is True}
        return [row["name"] for row in rows
                if isinstance(row, dict) and row.get("name") in on and row.get("source") == "user"
                and row.get("status") == "available"]

    def _bundle(self, rows: list, claimed: set[str] | None, at_start: list[str] = ()) -> list[dict]:
        """Each product the buyer has in hand, in the list's order, for the bundle view: those a licence is claimed for, and
        those installed here that none is claimed for. {"key", "name", "mark", "state", "progress"}: state is
        installed (waiting for its code), claimed (not docked), waiting_restart (docked since the client listed its tools, or one the next start docks) or
        ready, and progress says whether the product's progress page is there. Nothing when it isn't known what is claimed."""
        if claimed is None:
            return []
        bundled = _bundled_plugins()
        with _brought_lock:
            pending = {one for one in _brought_in if one not in _client_has}
        shown = []
        for row in rows:
            key = row.get("name") if isinstance(row, dict) else None
            look = product_identity.identity_for(key)
            if look is None:
                continue
            owned = key in claimed
            installed = row.get("source") == "user" and row.get("status") not in (None, "not_installed")
            if not (owned or (installed and key not in bundled)):
                continue
            if not owned:
                state = "installed"
            elif row.get("status") == "docked":
                state = "waiting_restart" if key in pending else "ready"
            else:
                state = "waiting_restart" if key in at_start else "claimed"
            shown.append({"key": key, "name": look.name, "mark": look.mark, "state": state,
                          "progress": _progress_path(key) is not None})
        return shown

    def set_expect(self, expect: tuple[str, ...]) -> None:
        with self._lock:
            self._expect = tuple(expect)

    def _claimed_set(self, standing: dict | None = None) -> set[str] | None:
        """The plugins' names a licence is claimed for, from the claimed_products hook, else from the standing yes's list
        (which names each claimed product but the KeyRing); None when neither is given or the hook fails. Runs unlocked."""
        if self._claimed_products is not None:
            try:
                found = self._claimed_products()
            except Exception:
                return None
            if not isinstance(found, (set, frozenset, list, tuple)):
                return None
            return {name for name in found if isinstance(name, str) and _PLUGIN_NAME.fullmatch(name)}
        if self._standing_yes is not None:
            return set(self._standing() if standing is None else standing)
        return None

    def _waiting_for(self, rows: list, claimed: set[str] | None) -> list[dict]:
        """The products the menu waits for a code for: each one a caller opened it for, and each installed on this computer
        (source user, not the KeyRing) that no licence is claimed for, as {"key", "name"}, in the list's order. Nothing
        when it isn't known what is claimed."""
        if claimed is None:
            return []
        bundled, waiting = _bundled_plugins(), []
        for row in rows:
            key = row.get("name") if isinstance(row, dict) else None
            if not (isinstance(key, str) and _PLUGIN_NAME.fullmatch(key)) or key in claimed:
                continue
            installed = row.get("source") == "user" and row.get("status") not in (None, "not_installed")
            if key in self._expect or (installed and key not in bundled):
                shown = row.get("display_name")
                waiting.append({"key": key, "name": shown if isinstance(shown, str) and shown else key})
        return waiting

    def _note_what_is_claimed(self, number: int) -> None:
        """Before a claim's pipeline runs: which products were claimed, and which wait. A failure here never stops the claim."""
        try:
            try:
                found = self._list_products()
            except Exception:
                found = []
            rows = [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []
            claimed = self._claimed_set()
            waiting = self._waiting_for(rows, claimed)
        except Exception:
            claimed, waiting = None, []
        with self._lock:
            if self._is_open(number):
                self._before, self._waiting = claimed, waiting

    def _note_the_result(self) -> None:
        """When a claim finishes, under the lock: what it was for. already: the product was claimed before this claim, or
        earlier in this visit. wrong: products wait, and this one isn't among them. waiting: the names still waiting."""
        key = _product_key(self.product)
        seen = {entry["key"] for entry in self._visit}
        already = key is not None and (key in (self._before or set()) or key in seen)
        waiting_keys = {entry["key"] for entry in self._waiting}
        wrong = bool(self._waiting) and key is not None and key not in waiting_keys and not already
        self._result = {"name": self.product, "key": key, "already": already, "wrong": wrong,
                        "waiting": [entry["name"] for entry in self._waiting if entry["key"] != key]}
        if self.product and not already:
            docked = (self._steps["tools"] == "done" and key not in _bundled_plugins()
                      and not {"restart", "turned_off_notice", "turned_off_terminal_notice"} & set(self._notices))
            self._visit.append({"name": self.product, "key": key, "docked": docked})
            if docked and key:
                note_brought_in(key)  # one restart brings in every product docked since the client last listed its tools

    def claim_running(self) -> bool:
        """Whether a claim is running on this page now: a try that has started and hasn't ended, in one of RUNNING's states."""
        with self._lock:
            return not self._stopped and self.state in RUNNING

    def _is_open(self, number: int) -> bool:
        self._expire_if_due()
        return self._try_open and number == self._try and not self._stopped

    def _end_try(self) -> None:
        self._try_open, self._claim_email = False, None

    def _stop_in(self, state: str) -> None:
        if state in _TAKES_A_TRY:
            self.tries_left -= 1
        if self.tries_left <= 0:
            self.state = "too_many_tries"
            self._close_soon()
        else:
            self.state = state

    def _close_soon(self) -> None:
        self._deadline = min(self._deadline, _clock() + self._grace_s)
        self._expires = min(self._expires, datetime.now(timezone.utc) + timedelta(seconds=self._grace_s))
        self._changed.notify_all()

    def _expire_if_due(self) -> None:
        if self._stopped or self.state in _ENDED or _clock() < self._deadline:
            return
        self.state = "expired"
        self._end_try()
        self._changed.notify_all()

    def _message(self) -> str:
        if self.state in RUNNING:
            return ""
        if self.state == "done":
            if not self.product:
                return WORDS["done_no_product"]
            result = self._result or {}
            if result.get("already"):
                return _fill(WORDS_DRAFT["already_activated"], product=self.product)
            if result.get("wrong"):
                return _fill(WORDS_DRAFT["wrong_product"], product=self.product, waiting=" and ".join(result["waiting"]))
            return _fill(WORDS["done"], product=self.product)
        if self.state == "kit_refused" and self._kit_refusal:
            return self._kit_refusal
        return _fill(WORDS[self.state], masked=self._masked)


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # HTTPServer's SO_REUSEADDR would let another socket share the port on Windows; the port is claimed exclusively.
    allow_reuse_address = False

    def __init__(self, page: _Page):
        self.page = page
        super().__init__((LOOPBACK, 0), _Handler)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)  # HTTPServer's own looks the host's name up, which can be slow
        self.server_name, self.server_port = LOOPBACK, self.server_address[1]

    def handle_error(self, request, client_address) -> None:
        """Silenced. The default prints a traceback to stderr, and a traceback can quote a request."""


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "CoreForged"
    sys_version = ""
    timeout = _CONNECTION_TIMEOUT

    def log_message(self, format, *args):  # noqa: A002 - the stdlib's signature
        """Silenced: a request line carries the token."""

    def handle_one_request(self) -> None:
        """The stdlib's, except that every method reaches _answer, so each one but GET and POST gets a 405 with this
        server's headers, not the stdlib's 501."""
        self._body_read = False
        try:
            self.raw_requestline = self.rfile.readline(65537)
            if not self.raw_requestline:
                self.close_connection = True
                return
            if len(self.raw_requestline) > 65536:
                self.requestline, self.request_version, self.command = "", "", ""
                self.send_error(414)
                return
            if self.parse_request():
                self._answer()
            self.wfile.flush()
        except OSError:  # a timeout or a dropped connection
            self.close_connection = True

    def send_error(self, code, message=None, explain=None) -> None:
        """Every error the stdlib's request parsing raises leaves with this server's headers and a short code, never
        with the stdlib's page, which quotes the request line and so the token."""
        self.close_connection = True
        self._json(code, {"error": "bad_request"})

    def _answer(self) -> None:
        page: _Page = self.server.page
        page.extras.expire()  # a count out of time goes with its scratch copy at any request, not only at a poll or a confirm
        if self.headers.get_all("Host") != [page.host]:
            return self._refuse(403, "forbidden")
        # The path as sent, from the request line: self.path has a leading "//" folded to "/" (gh-87389), which would
        # serve the page at //<token>, where its fetches would name the token as a host.
        if self.requestline.split()[1].startswith("//"):
            return self._refuse(404, "no_such_page")
        if self.command not in ("GET", "POST"):
            return self._refuse(405, "method_not_allowed")
        cookies = self.headers.get_all("Cookie") or []
        if self.command == "GET":
            visit = page.enter(self.path)  # an address the page made: spent by its first visit, never taken twice
            if visit is not None:
                return self._enter(*visit, page)
        route = page.route(self.path)
        if route is None:
            return self._refuse(404, "no_such_page")
        if not page.has_cookie(cookies):  # a press or a read with no cookie, or a wrong one: refused, and nothing changes
            return self._spent() if self.command == "GET" and route in ("", "/") else self._refuse(403, "forbidden")
        if self.command == "GET":
            if route in page.files:
                return self._send(200, *page.files[route])
            if route == "/status":
                shown = self.headers.get_all(TAB_HEADER)
                return self._json(200, page.status(True if shown == ["1"] else TAB_HIDDEN if shown == [TAB_HIDDEN] else False))
            if route == "/products":
                return self._json(*page.products())
        elif route in ("/claim", "/email", *_DOCK_ROUTES, _STANDING_ROUTE, _GATE_ROUTE, _AGAIN_ROUTE, _KEY_ROUTE,
                       _PROGRESS_ROUTE, *_EXTRAS_ROUTES):
            return self._post(page, route)
        self._refuse(404, "no_such_page")

    def _enter(self, visit: str, value: bytes | None, page: _Page) -> None:
        """A visit with an address the page made. The first is given the cookie and sent on to the page, which holds no token (a
        redirect keeps the address's #fragment). A spent one is told to open the menu again, whatever it carries: the cookie is
        scoped to the page's own path, so a browser never sends it with the address."""
        if visit == "spent":
            return self._spent()
        given = (("Set-Cookie", page.cookie_header(value)),) if visit == "spend" else ()
        self._send(303, b"", "text/plain; charset=utf-8", (("Location", PAGE_PATH), *given))

    def _spent(self) -> None:
        """The short page for a visit with an address that is spent, or to the page with no cookie."""
        self._send(403, _SPENT_PAGE, "text/html; charset=utf-8")

    def _post(self, page: _Page, route: str) -> None:
        if self.headers.get_all("Origin") != [page.origin]:
            return self._refuse(403, "forbidden")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse(415, "not_json")
        length = self._length()
        # A count carries a file, and only the owner's own page may send one: any other page has MAX_BODY, as for every other route, before a byte is read.
        if not length or length > (menu_extras.MAX_UPLOAD_BODY if route == menu_extras.COUNT_ROUTE and page.owner_screen() else MAX_BODY):
            return self._refuse(413, "too_large")
        raw = self.rfile.read(length)
        self._body_read = True
        if route in _EXTRAS_ROUTES:  # parsed only for the owner's own page (extras_answer): no other page has anything decoded
            return self._json(*page.extras_answer(route, raw))
        payload = _json_object(raw)
        if route == "/claim":
            fields = _claim_fields(payload)
            return self._json(*page.claim(*fields)) if fields else self._refuse(400, "bad_request")
        if route in _DOCK_ROUTES:
            name = _dock_fields(payload)
            if name is None:
                return self._refuse(400, "bad_request")
            return self._json(*page.change_docking(route, name))
        if route == _STANDING_ROUTE:
            switch = _standing_fields(payload)
            return self._json(*page.switch_standing_yes(*switch)) if switch else self._refuse(400, "bad_request")
        if route == _GATE_ROUTE:
            return self._json(*_gate_answer(payload, owner_screen=page.owner_screen(), kit_waits=page.kit_waits))
        if route == _AGAIN_ROUTE:
            return self._json(*page.again()) if payload == {} else self._refuse(400, "bad_request")
        if route == _PROGRESS_ROUTE:
            name = _dock_fields(payload)
            return self._json(*page.open_progress(name)) if name else self._refuse(400, "bad_request")
        if route == _KEY_ROUTE:
            key = _key_fields(payload)
            return self._json(*page.add_key(key)) if key else self._refuse(400, "bad_request")
        fields = _email_fields(payload)
        return self._json(*page.update_email(*fields)) if fields else self._refuse(400, "bad_request")

    def _length(self) -> int | None:
        value = (self.headers.get("Content-Length") or "").strip()
        return int(value) if _LENGTH.fullmatch(value) else None

    def _refuse(self, code: int, error: str) -> None:
        if self.command == "POST" and not self._body_read:
            length = self._length()
            if length and length <= _DRAIN_CAP:
                self.rfile.read(length)  # a body left unread would make closing the connection reset the answer
            self._body_read = True
        self._json(code, {"error": error})

    def _json(self, code: int, body: dict) -> None:
        self._send(code, json.dumps(body).encode("utf-8"), "application/json")

    def _send(self, code: int, body: bytes, content_type: str, extra: tuple = ()) -> None:
        if self.request_version == "HTTP/0.9":  # the stdlib would send a bare body: no status line, no headers
            self.request_version = "HTTP/1.0"
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        for name, value in extra:
            self.send_header(name, value)
        if code == 405:
            self.send_header("Allow", "GET, POST")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


_pages = threading.Lock()
_page: _Page | None = None


# --- The browser, kept off the gateway's pipes. The gateway speaks MCP on its stdin and stdout. A child that inherited
# them, such as the xdg-open or the browser webbrowser starts on Linux, or on Windows a program BROWSER names, could
# write into the stream, and on Windows such a child held the tool call up until the client let go of the pipes. So
# every child the launch starts gets DEVNULL in their place, and on POSIX a session of its own.

def _detached(options: dict, streams: tuple[str, ...] = ("stdin", "stdout", "stderr")) -> dict:
    """Popen's ``options`` for a child of the browser launch: each of ``streams`` that isn't a pipe to the gateway
    itself comes from DEVNULL, and on POSIX the child starts a session of its own, away from the gateway's terminal."""
    options = dict(options)
    for stream in streams:
        if options.get(stream) is not subprocess.PIPE:
            options[stream] = subprocess.DEVNULL
    if os.name == "posix":
        options["start_new_session"] = True
    return options


def _popen(args, **options):
    return subprocess.Popen(args, **_detached(options))


def _check_output(args, **options):
    """check_output pipes stdout itself: webbrowser reads the default browser's name from xdg-settings on Linux."""
    return subprocess.check_output(args, **_detached(options, ("stdin", "stderr")))


class _ScriptPipe:
    """What os.popen gives back, as webbrowser uses it: the child's piped stream, and close(), which waits for the child
    and answers None when it exits 0, else its exit status."""

    def __init__(self, process: subprocess.Popen, stream):
        self._process, self._stream = process, stream

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def close(self):
        self._stream.close()
        return self._process.wait() or None


def _os_popen(cmd, mode="r", buffering=-1):
    """os.popen, which webbrowser uses on macOS to hand osascript its script on stdin, with that child detached too."""
    piped = "stdin" if "w" in mode else "stdout"
    process = subprocess.Popen(cmd, shell=True, text=True, bufsize=buffering, **_detached({piped: subprocess.PIPE}))
    return _ScriptPipe(process, getattr(process, piped))


class _AsWebbrowserSees:
    """A module as webbrowser sees it during a launch: each name answers as the module's own, but those in ``own``."""

    def __init__(self, module, **own):
        self._module, self._own = module, own

    def __getattr__(self, name):
        return self._own[name] if name in self._own else getattr(self._module, name)


_LAUNCH_SUBPROCESS = _AsWebbrowserSees(subprocess, Popen=_popen, check_output=_check_output)
_LAUNCH_OS = _AsWebbrowserSees(os, popen=_os_popen)
_launching = threading.Lock()  # one launch at a time, so webbrowser's two names are swapped and put back in pairs


@contextlib.contextmanager
def _children_detached():
    """For one browser launch: webbrowser starts every child through its own names subprocess and os, so those two
    point at stand-ins that start each child detached (_detached), and are put back when the launch returns. The
    modules themselves never change, so nothing but webbrowser starts a child differently."""
    with _launching:
        saved = webbrowser.subprocess, webbrowser.os
        webbrowser.subprocess, webbrowser.os = _LAUNCH_SUBPROCESS, _LAUNCH_OS
        try:
            yield
        finally:
            webbrowser.subprocess, webbrowser.os = saved


def _open_browser(url: str, wanted: bool) -> bool | str:
    if not wanted:
        return "not tried: the caller asked for no browser"
    from coreforged_mcp import cfmcp_window_guard
    # The switch, or a home folder that isn't the account's own, closes the window.
    reason = cfmcp_window_guard.why_not("_open_browser")
    if reason:
        return f"not tried: {reason}"
    try:
        with _children_detached():
            return bool(webbrowser.open(url, new=1, autoraise=True))
    except Exception as e:  # never str(e): it can quote the address
        return f"failed: {type(e).__name__}"


def _same_hook(made_with, given) -> bool:
    """Whether ``given`` is the kind of hook ``made_with`` is: the same function or an equal bound method; a function or a
    closure built from the same code, which a caller may build afresh for each call; a partial of the same kind of function
    with the same arguments, as the gateway builds for each call; or an object of the same class."""
    if made_with is given or made_with == given:
        return True
    if isinstance(made_with, functools.partial) and isinstance(given, functools.partial):
        return (_same_hook(made_with.func, given.func) and made_with.args == given.args
                and made_with.keywords.keys() == given.keywords.keys()
                and all(_same_hook(made_with.keywords[key], given.keywords[key]) for key in made_with.keywords))
    code, other = getattr(made_with, "__code__", None), getattr(given, "__code__", None)
    if code is not None or other is not None:
        return code is other
    return type(made_with) is type(given)


def _same_hooks(made_with: tuple, given: tuple) -> bool:
    """Whether the live page made with ``made_with`` may answer a call that gives ``given``, hook by hook: a hook the call
    leaves out (None) has no say, and one it gives must be the kind the page has, so a page another caller left behind,
    with none or with other hooks, never answers for a call that passes its own."""
    return len(made_with) == len(given) and all(
        new is None or (old is not None and _same_hook(old, new)) for old, new in zip(made_with, given))


def open_page(*, pipeline: Pipeline | None = None, list_products: ListProducts | None = None,
              email_status: EmailStatus | None = None, update_email: UpdateEmail | None = None,
              dock_product: DockProduct | None = None, undock_product: DockProduct | None = None,
              standing_yes: StandingYes | None = None, switch_standing_yes: SwitchStandingYes | None = None,
              add_key: AddKey | None = None, claimed_products: ClaimedProducts | None = None,
              expect: tuple[str, ...] = (), fresh: bool = False, kit_waits=None,
              fragment: str | None = None, open_browser: bool = True, lifetime_s: float = LIFETIME_S,
              tries: int = TRIES, grace_s: float = GRACE_S) -> dict:
    """Start the page, or find the live one, and open it in the buyer's browser, once.

    Returns {"url", "browser_opened", "expires_at" (ISO, UTC), "state"}. A live page that can still take a claim is
    returned as it is, with nothing new started, when each hook it is given is the kind the page was made with
    (_same_hooks; a hook it leaves out has no say): a call that passes others replaces it, since those are the hooks that caller means to run, so a page
    left behind by another caller never answers for it. A page a claim is running on is never replaced, though: a call
    that passes other hooks is given it as it is, since the claim's code is claimed already. A page that has ended (done, expired or out of tries) is stopped, and
    a new one starts with a new token and port. The browser opens on a new page, and on a live one whose tab has been
    quiet past TAB_OPEN_S, since the buyer may have closed it. On a live page whose tab asked within TAB_OPEN_S it
    doesn't: the tab's next ask is told to reload, and browser_opened is REFRESHED. Nor does it while a launch of the
    last OPENING_S has had no ask from its tab: browser_opened is OPENING. ``fragment`` "email" opens the page at its
    email form. browser_opened is otherwise what the browser answered (True or False), or a short reason when it wasn't
    tried, and a launch the browser didn't take counts for nothing, so the next open tries again. open_browser False
    leaves the browser, and any tab, alone. Without a pipeline, every claim ends in server_error; without the email
    hooks, no email is on file and an update answers server_error. With both dock_product and undock_product the list
    offers Dock and Undock; without a hook, its route answers the code no_session. With standing_yes the list shows
    each product's standing yes that it names, and with switch_standing_yes as well each has a switch; without that
    one, POST /standing answers the code no_session. ``expect`` names, by plugin, the products the caller opened the menu for:
    the page says it waits for them until a licence is claimed for each. ``fresh`` retires a live page, whatever tab has it
    open, and starts a new one; a page a claim runs on is kept. With add_key the page offers its Add a key form, and
    claimed_products says which plugins a licence is claimed for. ``kit_waits`` says, for a kit's plugin, the words its gate answer waits with
    while the copy the gateway runs isn't the one installed (_gate_answer), or None when the kit can answer."""
    global _page
    if fragment not in (None, "email"):
        raise ValueError("fragment is None or 'email'")
    hooks = (pipeline, list_products, email_status, update_email, dock_product, undock_product, standing_yes,
             switch_standing_yes, add_key, claimed_products, kit_waits)
    with _pages:
        page = _page
        summary = page.summary() if page is not None else None
        replace = summary is None or summary["state"] in _ENDED
        if not replace and fresh and not page.claim_running():
            replace = True  # the caller wants a menu of its own: the live page is retired, and a claim running on it never is
        if not replace and not _same_hooks(page._hooks, hooks):
            replace = not page.claim_running()  # a claim's code is claimed already: the page it runs on is never dropped
            if not replace:
                log.warning("A claim is running on the menu, so a call that passes other hooks was given the page as it is")
        if replace:
            if page is not None:
                page.stop("a new page replaced it")
            page = _page = _Page(pipeline, list_products, email_status, update_email, lifetime_s, tries, grace_s,
                                 dock_product, undock_product, standing_yes, switch_standing_yes, add_key,
                                 claimed_products, expect, kit_waits)
            summary = page.summary()
        elif expect:
            page.set_expect(expect)
        opened = page.find_a_tab() if open_browser else None  # REFRESHED or OPENING, or None to launch
    suffix = f"#{fragment}" if fragment else ""
    if opened is None:
        # Every launch, the first too, is given an address of its own, which no reply has held, so no reply can race the browser for
        # it and a visit by it is the buyer's own screen (owner_screen). The reply carries the page's address as the way back in.
        launch = page.launch_address() + suffix if open_browser else page.url + suffix
        opened = _open_browser(launch, open_browser)
        if open_browser:
            page.launched(opened is True)
    # The browser took the launch, or has the page open: the reply keeps the page's address. It didn't, and that address is
    # spent: the reply carries an unspent one instead, the buyer's way back in (the gateway's sentence for the buyer names it).
    url = page.reply_address(opened is True or opened in (REFRESHED, OPENING)) + suffix
    return {"url": url, "browser_opened": opened, "expires_at": summary["expires_at"], "state": summary["state"]}


def current_page() -> dict | None:
    """The live page as {"url", "expires_at", "state", "tries_left"}, or None when no page is live."""
    with _pages:
        page = _page
    return page.summary(handed=True) if page is not None else None


def stop_page(reason: str = "stopped") -> None:
    """Stop the live page, if there is one: for the gateway as it stops, the CLI, and tests. The reason is logged."""
    global _page
    with _pages:
        page, _page = _page, None
    reset_brought_in()
    if page is not None:
        page.stop(reason)

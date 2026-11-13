# Which keys each product can use

Several CoreForged products can run in one gateway. Each of them uses only the keys granted to it. This page sets out
how the gateway and the KeyRing keep the products' keys apart, and where that stops.

The KeyRing grants each key to a name, its principal: the name a product's tools run under. A product's keys are granted
to the product's principal, as in `coreforged-mcp keyring add <name> --grant dam`.

## The rules

1. **Each product has one principal of its own, and it is fixed.** Digital Analytics Manager's is `dam` and Paid Media
   Manager's is `pmm`.
   - A product's principal is never `admin`, `_admin`, `default` or `_default`, and no two products share one.
   - `caller_aliases.json` never maps a product's principal to another name, nor another name to it. An entry that
     tries is ignored.
   - A product's principal with no entry of its own in the grants has no grants. It never falls back to the
     `_default` entry.
2. **A product's tools run as its principal.** The gateway wraps each tool a product brings as it docks the product.
   While the tool runs, the KeyRing serves that product's principal and no other.
3. **The first tool called decides.** When one product's tool calls another product's code, or calls another
   product's tool through the gateway, all of it runs as the first product. It can't reach the other product's keys.
4. **Outside a tool call there is no principal and no key.** Code a product runs as it loads, a thread it starts, and a
   callback that runs outside any tool call can use no key.
   - The one exception is a Python that starts each thread with a copy of its starter's context, as Python 3.14's
     free-threaded builds do, and as `-X thread_inherit_context` or `PYTHON_THREAD_INHERIT_CONTEXT` makes others do.
     There, a thread a product's tool starts carries that product's principal, as a task the tool starts does. It
     reaches only that product's own keys, and only while the product is docked.
5. **The KeyRing's own tools run as the caller the gateway was started with.**
   - Tools such as `keyring_list_available` and `keyring_authenticated_request` run as the caller `COREFORGED_CALLER`
     names, else the one `KEYRING_DEFAULT_CALLER` names, else `default`. The KeyRing reads it at each call.
   - A caller that is a product's principal, in any case, isn't used: the KeyRing's own tools then run as no principal
     and can use no key, since only that product's own tools run as it. The one exception is a gateway started with a
     loadout, by `coreforged-mcp run --loadout <name>` or by an entry that `coreforged-mcp init --loadout <name>`
     wrote, whose launch names a product's principal: it runs them as that principal, and as no other product's.
   - So changing the caller while the gateway runs can't make them a product's.
   - A gateway started with no loadout docks the products claimed and installed on this computer, and so does one
     started with a loadout that isn't installed.
   - `coreforged_status` says which applies, and why when they run as no principal.
6. **A wildcard reaches no product's keys but its holder's own.**
   - A product's keys are the names the KeyRing declares for that product's own requests, and any name granted by name
     to that product's principal. Digital Analytics Manager's declared names are its Google Analytics, Search Console
     and PageSpeed names, and Paid Media Manager's are its Google Ads names.
   - A `*` grant reaches every key you keep for yourself and none of a product's, unless it is that product's own
     grant: `"dam": ["*"]` reaches Digital Analytics Manager's keys and your own, never Paid Media Manager's. An `admin`
     grant of `*` is no exception.
   - A caller granted a product's key by its exact name keeps it, as `coreforged-mcp keyring add <name> --grant
     <caller>` grants it.
   - So granting one of your own keys to a product by its name makes it that product's key: from then on no other
     caller's `*` reaches it, your agent's included, until you grant it to that caller by its name too.
   - The grants of `default` and `_default` never reach a product's key, by name or by `*`.
   - `keyring_list_available` lists only the keys the caller can use. A call refused a product's key is told to use it
     through that product's own tools.
7. **A product's principal works only while the product is docked.** When a product undocks, the KeyRing stops serving
   its principal at once, including to anything the product left running.
8. **The checkout ledger names who, through what.** Each line in `~/.coreforged/keyring/checkout_ledger.jsonl` for a
   key used or refused names:
   - the principal (`agent`), or none;
   - the tool whose call it was (`tool`);
   - where the principal came from (`principal_from`): the product's tool (`wrapper`), the caller the gateway was
     started with (`loadout`), or nowhere (`none`).

   A line also marks each product's principal as the product docks (`docked`) and undocks (`undocked`), so the ledger
   shows when each principal could be used.
9. **What this keeps apart, and what it doesn't.**
   - It keeps each product's keys out of the other products' code. An agent reaches a product's keys only through that
     product's own tools, or through a grant of that key by its exact name.
   - It doesn't stop code that runs as the computer's own user. Such code can read the KeyRing's files directly, so
     install products only from CoreForged.
   - It doesn't contain a product that changes something every product in the gateway shares, such as switching off
     certificate checks for every connection. Reviewing each product's code before it ships is what catches that.

## Your yes to a dock

<!-- The wording of this section was approved on 2026-10-19. -->

A product docks only on your yes, and you give a new yes by typing y at a terminal. For one dock, you press Dock beside
the product on your CoreForged menu, which opens a terminal window where you type y (or, when it can't open one, shows
you the command to run), and the menu finishes the dock once you do. You can also run `coreforged-mcp dock <product>`
yourself, which lets your agent dock that product once, within the next ten minutes, or answer y when `coreforged-mcp
call` asks at your terminal whether to dock the product for this run, which docks it for that one call. For more than
one dock, you give the product a standing yes, which lets your agent dock it whenever a task needs it. You turn on its
switch on the menu, "Claude may dock this when a task needs it", which opens a terminal window where you type y, and
that yes has no time limit. Or you run `coreforged-mcp dock-allow <product>`, adding `--for` and a time of up to a year,
such as `--for 8h`, if you want it to end. You take a standing yes back with one press of the switch, or with
`coreforged-mcp dock-revoke <product>` at a terminal. Your agent's app no longer asks you for a yes, and allowing a
CoreForged tool in the app doesn't give one. A standing yes given in an earlier version, on the menu's old switch or in
the old dialog, doesn't count until you keep it: run `coreforged-mcp dock-keep` at a terminal to keep it, or
`coreforged-mcp dock-clear` to clear it. Until you do, CoreForged's status lists it.

Each switch is for one product, and it starts off when you claim the product. The menu shows since when it has been on
and how it was turned on: typed in a terminal, or, for a yes from an earlier version that you kept, on this menu or when
Claude asked you. Each yes you give with `dock` or `dock-allow`, and each one taken back, writes a line in the checkout
ledger naming the product and how (`standing_yes_on` or `standing_yes_off`, by `terminal`, by `terminal-once` for a yes
for one dock, or by `menu`, and by `elicitation` for a yes the old dialog gave), and each dock's line says which yes it
docked on (`consent`). CoreForged writes the `standing_yes_on` line before it gives a yes, and gives none when it can't
write the line, so a switch that is on with no such line behind it was set by something other than CoreForged: turn it
off.

What the yes holds against, and what it doesn't:
- It holds against an agent limited to MCP tools. No tool gives the yes, and nothing an agent passes counts as one.
- An agent that drives your browser, or sends HTTP requests to the menu with its address, can press Dock or turn a
  switch on as if it were you. That only opens a terminal window, and nothing is given until y is typed there, though
  an agent that drives your computer can type it. Writing the yes's file in `~/.coreforged` gives no yes, since a yes
  counts only as the KeyRing signed it, but code that runs as you can read the KeyRing's files, as 9 above says. An
  agent with a shell, the browser or the computer can be any of them.
- It holds against a hook in your agent's app. The app asks nothing for a dock, so nothing a hook answers counts as
  your yes.
- An agent with a shell can answer y for you at any terminal that asks for your yes, `coreforged-mcp call`, `dock` and
  `dock-allow` included, by running the command in a pseudo-terminal and typing after the question shows. What was
  typed before the question shows is dropped, so it can't answer.

The yes decides what docks. It isn't a sandbox: it doesn't contain an agent that runs with your own access to this
computer.

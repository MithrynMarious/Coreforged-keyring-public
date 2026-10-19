# Which keys each product can use

Several CoreForged products can run in one gateway. Each of them uses only the keys granted to it. This page sets out
how the gateway and the KeyRing keep the products' keys apart, and where that stops.

The KeyRing grants each key to a name, its principal. A product's keys are granted to the product's principal, as in
`coreforged-mcp keyring add <name> --grant dam`.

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

A product docks only on your yes: you press Dock beside it on your CoreForged menu, you say yes in the dialog Claude
Code shows when your agent asks, you answer y when `coreforged-mcp call` asks at your terminal, or you have given that
product a standing yes, which lets your agent dock it when a task needs it. A standing yes is the product's switch on
the menu, "Claude may dock this when a task needs it", which "Don't ask again for this product" in the dialog also turns
on. Each switch is for one product, and it starts off when you claim the product. The menu shows since when it has been
on and how it was turned on, and you can turn it off there at any time. Each change to it writes a line in the checkout
ledger naming the product and how it was set (`standing_yes_on` or `standing_yes_off`, by `menu` or by `elicitation`),
and each dock's line says which yes it docked on (`consent`). CoreForged writes the `standing_yes_on` line before it
turns a switch on, and leaves the switch off when it can't write the line, so a switch that is on with no such line
behind it was set by something other than the menu or the dialog: turn it off.

What the yes holds against, and what it doesn't:
- It holds against an agent limited to MCP tools. No tool gives the yes, and nothing an agent passes counts as one.
- Three kinds of agent can turn a switch on and press Dock as if they were you: one that drives your browser, one that
  sends HTTP requests to the menu with its address, and one that writes files in `~/.coreforged`. An agent with a
  shell, the browser or the computer can be any of them.
- In Claude Code, an Elicitation hook of your own can answer the dialog for you.
- An agent with a shell can answer y for you when `coreforged-mcp call` asks, through a pseudo-terminal.

The yes decides what docks. It isn't a sandbox: it doesn't contain an agent that runs with your own access to this
computer.

# Changelog

All notable changes to `coreforged-mcp` are recorded here. This project follows
semantic versioning.

## [1.5.5] — <release date>

Run `pipx upgrade coreforged-mcp` (or `pip install -U coreforged-mcp`).
The KeyRing, Digital Analytics Manager, Paid Media Manager, Engine Optimization
Manager, Business Plan Builder and Financial Foundation are each at 1.5.5 now,
and each needs gateway 1.5.5 or later. Your keys, your claimed products and the
products you have installed carry over. The first time 1.5.5 starts, an
Activation code that is still kept in a plain file moves onto your KeyRing and
leaves that file. What you will notice: a product you claimed docks every time
CoreForged starts, a claim can unlock the kit's guide with no decode step, and
the messages name your CoreForged menu first and the terminal last. Read
Changed first, and Known limits before you rely on this release.

If you are coming from 1.5.2 or earlier, read 1.5.3's entry below as
well. Its first-run steps happen the first time 1.5.5 runs.

### Added

- **A product you claimed docks every time CoreForged starts.** Your claim
  is your standing yes, so the product's tools are in the list Claude reads when
  it connects, and a restart no longer undocks them. This holds for products you
  claimed before 1.5.5, too. The switch under the product in your CoreForged
  menu turns it off: Off undocks it at once and keeps it off at every start,
  and the menu's On turns it back on, with no code to type. Claude can't dock a
  product you turned off.
- **A claim can unlock the kit's guide, with no decode step.** For a product
  you installed with `install-plugin`, CoreForged finds the folder you unzipped
  the kit into, next to the kit's zip, and remembers it, so leave that folder
  where the unzip made it. When you claim, it opens the guide in that folder
  with the Activation code your KeyRing holds, once the guide matches what
  CoreForged signed. It looks only in that folder, never follows a link out of
  it, and leaves a guide exactly as it is when it can't open it. If a guide
  stays locked, the menu names the cause and what to do. `decode` stays as the
  terminal's second try.
- **Claude can claim, dock, undock and redock your products, and never sees
  a code.** Your Activation codes now live on the KeyRing alone: a claim no
  longer writes the code into a plain file. Two new tools work with the codes
  the KeyRing holds: `coreforged_claim` records a claim for a product you
  already added, and `coreforged_redock` docks a product again. They sit beside
  `coreforged_dock` and `coreforged_undock`. No tool reply, log line or error
  carries a code, and Claude leaves alone a product you turned off.
- **`keyring revoke-grant` takes back one grant.** It removes one key's
  grant for one caller and leaves the key and its other grants exactly as they
  were. If that caller holds no grant to the key, it says so and changes
  nothing.
- **The menu's address works once.** The first visit to your menu's address
  sets a cookie in your browser, and every press on the page needs it, so only
  the browser that opened your menu can change your product switches. An
  address that was already used says so, and a page that timed out says: "This
  page has expired. Go back to Claude and say: Open my CoreForged menu."
- **Your CoreForged menu shows a card for each question you can answer there.** [needs his yes]
  A choice, a step to approve, typed words and the confirm after a reopen each
  show as a card, and Your answers lists what you already answered, so you can
  change it. [needs his yes] Only the browser that opened your menu can answer a
  card, so the AI's own tools can't. [needs his yes]
- **A log on your computer records your answers, so an edit to it shows.** [needs his yes]
  It holds each answer you give to a step that spends, publishes, sends, deletes
  or uses a key, and each attempt that was refused. [needs his yes] Your menu, and
  `coreforged-mcp gate <product> --all` at a terminal, say whether the log is
  whole, or where it first breaks. [needs his yes]
- **EOM's tracker asks before it spends with an AI assistant's key, and your yes
  is the ceiling.** [needs his yes] Your yes covers one plan for one site folder
  and is kept in memory only. [needs his yes] Each request counts against it
  once, a run stops before the request that would pass it, and the KeyRing
  refuses a spend-limited key outside a run you approved. [needs his yes]
- **Your products share one business folder.** [needs his yes] CoreForged keeps
  one record, on your computer, of where your business's files are, makes the
  folder only on your yes, and asks you on your CoreForged menu which business it
  is when there are two. [needs his yes] A product asks only what is new, because
  CoreForged lists what each product has recorded, and it never returns an
  answer's text. [needs his yes]
- **`install-bundle` installs every kit in a release zip, or in a folder of kit
  zips.** [needs his yes] It installs them one after another, and a kit that
  can't be installed stops nothing else. [needs his yes] It ends with the steps
  in order: claim every kit in one visit to your CoreForged menu, then restart
  only once, at the end. [needs his yes]
- **Your CoreForged menu can install a kit.** [needs his yes] You choose the file,
  see what it holds, and confirm, all on your own page. [needs his yes] The menu
  takes only a CoreForged kit that CoreForged's release key signed, and refuses
  any other file in one sentence, so install that one at the terminal. [needs his yes]
- **A new tool, `coreforged_stage_box`, makes the AI follow a stage's own manual
  before the journey goes on.** [needs his yes] The AI opens the stage's part of
  the manual, then checks its output against the stage's list, and the kit moves
  on only after a recorded pass that follows the opening. [needs his yes] It is a
  soft gate: it slows the AI so you can follow along, and it doesn't stop a
  program that edits the journey file. [needs his yes]
- **`keyring list` shows what is on your KeyRing, never a value.** [needs his yes]
  It gives each key's name, who may use it and when it was added. [needs his yes]
- **`keyring add --from-clipboard` and your menu's Add a key form are new ways to
  put a key on your KeyRing.** [needs his yes] `--from-clipboard` reads the key
  and then clears your clipboard, and the form works only on the page that opened
  in your own browser. [needs his yes] `keyring add` ends by saying Stored and the
  key's name, or why it didn't. [needs his yes]
- **Paid Media can build and change your Google Ads, but only with your yes to the
  exact list.** [needs his yes] `pmm_ads_build` makes budgets, Search campaigns,
  ad groups, keywords, responsive search ads, sitelinks, callouts and structured
  snippets, all paused, `pmm_ads_negatives` adds negative keywords, and
  `pmm_ads_remove` removes what Paid Media made. [needs his yes] Nothing is made
  or changed in Google Ads until you approve the list (Google only checks the
  batch first), on Paid Media's approval form or with `coreforged-mcp paid-media
  apply` in your own terminal; a remove is final, and a change to a published
  campaign takes effect as soon as you approve it. [needs his yes]
- **You set a daily total for Paid Media's budgets, and you can switch its writes
  off.** [needs his yes] The total is the most your account's daily budgets may
  add up to, and only your own answer sets it. [needs his yes] `pmm_ads_writes_off`
  stops every write, only you switch writes back on, with
  `coreforged-mcp paid-media writes-on`, and `pmm_ads_ledger` lists each batch
  with what it made and removed. [needs his yes]
- **`dam_ga4_report` reads a report 500 rows at a time and says when a reply is
  only part of the data.** [needs his yes] A truncated reply says where the next
  page starts, with `next_offset`, up to 5,000 rows; past that it says to
  narrow the report. [needs his yes] DAM checks a filter before it
  sends it, and refuses a filter or a breakdown that could pick out one visitor,
  such as an email, an ID number or a user field. [needs his yes]
- **DAM builds the consent setup for Tag Manager and checks it against its
  sources.** [needs his yes] The import file holds one consent tag, Consent Mode
  v2 with regional defaults, the event for the visitor's choice, and blocks that
  keep every other tag off your privacy page and your sign-in pages. [needs his yes]
  The engine refuses a standard it can't use, and a visitor's Global Privacy
  Control signal wins over a saved choice. [needs his yes]
- **DAM keeps a findings ledger of what you have confirmed about your numbers.** [needs his yes]
  Each entry is sealed by your own yes, a line is never edited or removed, and
  `ledger.md` beside it is a copy you can read. [needs his yes] `dam_ledger` lists
  it, an entry is only a proposal until you say yes, and
  `coreforged-mcp import-seeds` puts a file's entries on it as proposals. [needs his yes]
- **DAM's dashboard has a Period drop-down and a compare calendar, and PageSpeed
  needs a key of your own.** [needs his yes] The drop-down offers a one-day view,
  called Yesterday when the newest day is yesterday, and the calendar picks the
  two weeks the tiles compare. [needs his yes] PageSpeed refuses scans without a
  free key of your own, so DAM asks whether to put one on your KeyRing. [needs his yes]

### Changed

- **The messages name your CoreForged menu first and the terminal last.**
  `install-plugin` ends by telling you to claim in your CoreForged menu. The
  KeyRing, Digital Analytics and Paid Media installs claim before CoreForged is
  connected to your AI tool, so they start the claim at a terminal with
  `coreforged-mcp claim`, with nothing after it, and it opens the same page. No
  message tells you to put your Activation code on a command line, and
  `decode`'s help says its code comes from your KeyRing.
- **One name, one address.** Every message, page and install step says
  Activation code, and every one that sends you to us gives
  corporate@coreforged.com.
- **One restart sentence.** The lines that tell you to restart say:
  Restart the program you use to access your AI.
- **`decode` says why a guide is locked.** Its summary reads `locked (no
  Activation code on this computer opened it)`, or, for a code you typed,
  `locked (the Activation code you typed didn't open it)`. In decode's summary,
  a guide that another program holds, or that your account can't read, shows as
  error, and the menu says CoreForged can't read it.
- **The Digital Analytics and Paid Media installs follow the menu too.**
  Both copies of each INSTALL.md, the ones inside CoreForged and the ones in the
  kits, claim on the page that `coreforged-mcp claim` opens, with nothing after
  it, say what each refusal means when the menu doesn't take your Activation
  code, and say what to do when a guide stays locked. When Paid Media can't
  reach the KeyRing, it tells you to open your CoreForged menu and press Dock.
- **`keyring remove` asks you first.** [needs his yes] At a real terminal you
  type the key's name, and Enter alone keeps the key. [needs his yes] An agent's
  shell, a pipe or a test runner gives no terminal, so nothing is asked and
  nothing is removed, and the AI's own tool for removing a key asks you on your
  CoreForged menu. [needs his yes]
- **`claim` tells you where your guide is.** [needs his yes] When a kit's guide
  comes inside its zip and `claim` opened nothing, it no longer sends you to
  download a guidebook: it names the guide, says it is in the folder you unzipped
  the kit into, and gives the command that opens it. [needs his yes] When `claim`
  has opened the guide, it says the guide is open and ready to read. [needs his yes]
- **`install-plugin` replaces a kit's own skills without asking.** [needs his yes]
  A skill that an earlier install of the kit put in `~/.claude/skills` is
  replaced when a signed record of the kit on your computer lists it. [needs his yes]
  A skill you wrote or changed is never replaced unless you add
  `--replace-skills`. [needs his yes]
- **The Digital Analytics and Paid Media INSTALL.md files open with your CoreForged
  menu.** [needs his yes] They tell you to ask your AI assistant: Open my CoreForged
  menu, and keep the terminal install for when it can't open it. [needs his yes]
  They also cover three Windows failures: an ARM computer (install the x64 Python,
  and what a `cryptography`, Rust or `link.exe` error means), `WinError 32` (quit
  everything that runs CoreForged before you install), and the `~oreforged_mcp`
  folder an interrupted install leaves. [needs his yes]

### Fixed

- **In 1.5.3, `init --client claude-desktop` could write a file Claude
  Desktop doesn't read.** On some Windows Store builds of Desktop, the tools
  never appeared after the restart, and `init` had written the bare name
  `coreforged-mcp` as the command. In 1.5.5, `init` finds the file your Desktop
  reads, writes an absolute command, and says which file it wrote and why it
  chose it. If it can't find where CoreForged is installed, it writes nothing
  for Desktop and says so.
- **In 1.5.3, a product you claimed could be missing from Claude's tool
  list.** A product docked only when a task needed it, and Claude Desktop
  didn't take the later change to the tool list, so Business Plan Builder's
  tools never reached Claude, even while docked. In 1.5.5 a claimed product
  docks at start (see Added).
- **In 1.5.3, a claim also wrote your Activation code into a plain file.**
  The KeyRing kept the code, and so did `identity.json`. In 1.5.5 the code stays
  on the KeyRing, and `identity.json` keeps only what isn't secret: the product,
  the masked email, the time and its capabilities.
- **In 1.5.3, `keyring add` took a value equal to the key's own name, and a
  grant to a caller named like the key, then printed a restart line that named
  that caller.** In 1.5.5, `keyring add` and `keyring oauth` refuse a value that
  is the key's own name, a grant to the key's own name, and a caller named like
  any key on your KeyRing. Each refusal says how to get out and saves nothing.
- **In 1.5.3, a guide that your Activation code opened at its start, but
  that was damaged further in, read as locked, and the message sent you to check
  your Activation code.** In 1.5.5, a guide that your claimed Activation code
  opens at its start, but that then fails to decrypt, reads damaged. `decode`
  lists it as `damaged (unzip the kit again into the same folder and replace the
  files when asked)` and leaves the guide exactly as it was. The warning that
  told you to check the code no longer prints above such a guide, and `claim`
  has its own line for files that look cut off or damaged. This holds for the
  KeyRing, EOM, Business Plan Builder and Financial Foundation guides; see Known
  limits for the other two.
- **In 1.5.3, some lines sent you the wrong way.** INSTALL.md's loadout
  lines for Business Plan Builder and Financial Foundation matched no loadout,
  so they loaded the KeyRing alone, and `keyring add` told you to restart a
  gateway you never started. In 1.5.5 those lines name the menu step, and the
  one restart sentence.
- **In 1.5.3, a connection the KeyRing made from a fresh Windows computer could
  fail with "unable to get local issuer certificate."** [needs his yes] A fresh
  Windows adds a trusted root only when one of its own programs needs it, and
  Python reads the store without ever causing that. [needs his yes] In 1.5.5 the
  operating system checks each connection's certificate, as Windows does for its
  own programs, and CoreForged installs the `truststore` package for it. [needs his yes]

### Known limits

- **1.5.3's limits still hold, except two: removing a key now asks you, and
  `install-plugin` now catches a damaged plugin file before it can use an
  activation.** [needs his yes] 1.5.3's entry below has two of them and points to
  1.5.2's entry for the rest. [needs his yes] These come with 1.5.5:
  - **A damaged Digital Analytics or Paid Media guide still reads
    locked.** Those two guides are sealed in a way that can't tell a wrong
    Activation code from a damaged file, so `decode` and the menu say the guide
    is locked for a different Activation code, and adding the code won't help.
    If you added the Activation code that came with the kit and the guide stays
    locked, unzip the kit again into the same folder and replace the files when
    asked. If it happens again, write to corporate@coreforged.com.
  - **Some damage inside a guide's sealed text reads locked.** A stray
    character, a line break or a trailing space in the sealed text of the
    KeyRing, EOM, Business Plan Builder or Financial Foundation guide makes
    `decode` and the menu say it is locked, not damaged. Unzip the kit again into
    the same folder and replace the files when asked. If it happens again, write
    to corporate@coreforged.com.
  - **The menu can count a damaged guide as locked.** [needs his yes] After an install,
    the menu's note about the guides it installed counts a damaged guide as
    locked until your claim is saved, and after it for the damage above, so it
    asks for your Activation code and doesn't say the guide may be
    damaged. [needs his yes] If the guide stays locked after you add the right code, install the
    kit again, as the note says. If it stays locked, write to
    corporate@coreforged.com.
  - **The KeyRing kit gives two cures for a damaged guide.** Its
    INSTALL.md says to unzip the kit again into "a folder of its own" in one
    place, and into "the same folder", replacing the files when asked, in
    another. Both work.
  - **`decode` reads a guide as failed if its opened text contains the
    words `[DECRYPTION FAILED`.** CoreForged's own guides don't contain them. A
    guide you edited to include them would be left as it was and read as failed.
  - **You can still type your Activation code after `claim` at a
    terminal.** It works for now, but it leaves the code in your shell's
    history, so use your CoreForged menu. A later release will refuse it.
  - **The KeyRing's guide still opens with `decode` after the claim.**
    The claim doesn't open `CFKR_RefinedWisdom1.md` by itself. After you claim,
    go inside the folder the unzip made for the KeyRing kit, a folder of its own,
    and run `coreforged-mcp decode .`.
  - **Digital Analytics and Paid Media can still send you to `.mcp.json`.** [needs his yes]
    When either finds the wrong caller, its messages tell you to set the caller
    in `.mcp.json` (INSTALL.md step 4), and Digital Analytics names that file
    when it finds no KeyRing docked as well. [needs his yes]
  - **Where your system has a keystore, your Activation codes on the KeyRing
    are safe from a copy, a backup or a sync of your `.coreforged` folder.** [needs his yes]
    Without one, the KeyRing's key is a file in that folder, and a copy of the
    folder carries it with the codes. [needs his yes] They are not safe from a program
    running as you, which can ask your system's keystore for the key. [needs his yes]
    Run only commands and scripts you trust under your account.

## [1.5.3] — 2026-11-12

Run `pipx upgrade coreforged-mcp` (or `pip install -U coreforged-mcp`). The
KeyRing, Digital Analytics Manager, Paid Media Manager and Engine Optimization
Manager are each at 1.5.3 now, Business Plan Builder and Financial Foundation
join them at 1.5.3, and each needs gateway 1.5.3 or later. Your keys, your
claimed products and the products you have installed carry over. A KeyRing from
1.5.2 starts with no new step. What changes is what some KeyRing commands ask of
you: a command that replaces a key, puts back one you removed, lets a key go to
a new host, changes who may use your keys, or re-signs the KeyRing's files now
asks you to type an answer at your own terminal. Read Changed first, and Known
limits before you rely on this release.

If you are coming from 1.5.1 or earlier, read 1.5.2's entry below as well. Its
first-run steps happen the first time 1.5.3 runs. The products' downloads were
last at KeyRing 1.5.1, Digital Analytics Manager 0.2.1, Paid Media Manager 0.3.0
and Engine Optimization Manager 0.1.1, and each moves straight to 1.5.3.

### Added

- **Business Plan Builder and Financial Foundation are CoreForged products.**
  The CoreForged menu offers them as "An interview-led business plan for a small
  business" and "Financial planning for a small business". They dock like the
  other products, and both are in the Small Business Bundle. In Business Plan
  Builder, a step that is yours counts only on your own answer, given in your AI
  app, on your CoreForged page or in your own terminal. `coreforged-mcp gate
  --help` names the products it serves.
- **A key you removed stays removed until you put it back yourself.** The
  KeyRing keeps a list of removed keys, signed like its other files. Putting a
  key back asks you to type its name at your own terminal. If the list couldn't
  be updated when you removed a key, the warning gives the steps: re-sign, then
  run the remove command again so the list records it.
- **A signed file that goes missing is refused, like one that was edited.** The
  file that holds the KeyRing's control-file signatures (`control_sigs.json`)
  names each file it signs. Deleting the list of removed keys, or a callers file
  the KeyRing signed, doesn't wipe it: the KeyRing refuses until you re-sign. A
  KeyRing that never wrote a callers file keeps the built-in default. If
  `control_sigs.json` itself has changed since it was signed, the KeyRing
  refuses all its control files.
- **A sign-off typed before its work is done doesn't count yet.** On your
  CoreForged page and in your terminal, a product's sign-off counts only once
  the work it waits on is done. If you type it early, both places turn it away
  in the same words, and nothing is recorded.

### Changed

- **What asks for a typed answer.** Each of these runs only at a real terminal
  you open yourself (PowerShell, cmd or macOS Terminal), not through your agent.
  It asks you to type an answer to go on. To stop, press Enter alone. An agent
  that runs one is refused, and the refusal shows the command on its own line
  for you to run.
  - Replacing a key already on the ring (`keyring add --replace` or `keyring
    proxy anthropic --replace`), and putting back a key you removed: type the
    key's name, not the key itself. Then paste the new key at the hidden prompt.
  - `keyring oauth`, when it would replace a key or put a removed one back, asks
    the same way before your browser opens.
  - `keyring bind`, and `keyring unbind` with no host named: type the key's
    name. Bind a key only to hosts you trust with it. Taking off only the hosts
    you name doesn't ask.
  - `keyring set-caller`, `allow-caller` and `revoke-caller`: type the caller's
    name.
  - `keyring sign-control`: type sign. Sign only right after a change you made
    yourself.
- **sign-control says what a re-sign forgets.** When the KeyRing's list of
  removed keys is missing, its question starts with that: "The KeyRing's list of
  removed keys is missing. Re-signing starts the list again, empty, so any key
  removed earlier can then be added back without the KeyRing asking you." If you
  didn't delete it, close your AI apps first, then run sign-control yourself.
- **`consolidate` never writes over a key, and never puts a removed key back.**
  It reports a key already on your KeyRing as "Left as it is" and a removed one
  as "Not added", and each line gives the command to run yourself in PowerShell,
  cmd or macOS Terminal.
- **A refusal gives you the next step.** If you stop, if no answer can be read,
  or if what you typed doesn't match, the KeyRing says which and changes
  nothing. To go on, run the command again and type your answer exactly as
  shown.
- **Product names match the CoreForged menu everywhere.** The welcome page, the
  value-proposition page and the README use the menu's names. The KeyRing guide
  lists the three products that use its keys. Digital Analytics Manager's menu
  line now reads "your keys are in place, let's put them to use".
- **The KeyRing guide follows the new prompts.** It shows each typed answer
  beside its command, sets up Claude Desktop with one command (`coreforged-mcp
  init --client claude-desktop --caller my-agent`), and covers adding, rotating
  and removing keys, and what to do when your agent gets none of your keys. You
  run the bind yourself, and your agent gives you the command.
- **The code in your purchase email is called your Activation code.** The
  CoreForged menu, the claim command and the install guides use that name now.
  Older emails call it your Identity Shard. It is the same code, and it works as
  before.

### Fixed

- **In 1.5.2, a key could be replaced, or let go to a new host, without your
  yes.** A key on the ring could be replaced with no terminal: by `consolidate`,
  by `keyring proxy anthropic --replace` reading a second `.env` file, or by
  removing the key and adding it back. `keyring bind` and `unbind` asked
  nothing, so an agent could bind a key to a new host. In 1.5.3, each of these
  asks you at your own terminal or doesn't happen (see Changed).
- **A product whose guides the menu seals for you now installs.** The menu's
  download seals each guide with your Activation code, and the signature check
  refused every sealed guide as altered. Now a sealed guide passes only if your
  Activation code opens it to the text CoreForged signed, and every other file
  must still match byte for byte.

### Known limits

- **1.5.2's limits still hold**, and each one is in 1.5.2's entry below. Two
  more come with the typed answers:
  - **Removing a key asks nothing.** `keyring remove` runs without a terminal,
    so an agent can take a key off your ring. It can't put the key back without
    you.
  - **A typed answer stops an agent that works through its own shell. It doesn't
    stop a program already running as you.** As 1.5.2's limit on the yes prompts
    says, a program that sets up a terminal of its own can imitate what you
    type. Run only commands and scripts you trust under your account.

## [1.5.2] — 2026-11-10

Run `pipx upgrade coreforged-mcp` (or `pip install -U coreforged-mcp`). Digital
Analytics Manager, Paid Media Manager, Engine Optimization Manager and the
KeyRing are each at 1.5.2 now, and each needs gateway 1.5.2 or later. Your keys,
your claimed products and the products you have installed carry over. The first
time the gateway runs after you upgrade, it moves the KeyRing's master key into
your operating system's keystore and signs the KeyRing's own files, and it says
so. Two things then wait for your yes: a standing yes from an earlier version
is held until you keep it or clear it, and a product your project's `.mcp.json`
names waits for your standing yes at start. Read Changed first, and Known
limits before you rely on this release.

### Added

- **Your yes to dock a product is given at your own terminal.** Your assistant
  can ask to dock a product, but only you can say yes, by running a command in
  your own terminal. `coreforged-mcp dock <product>` lets it dock that product
  once. `coreforged-mcp dock-allow <product>` lets it dock whenever a task needs
  it, and `--for` with a length of time keeps the yes only that long.
  `coreforged-mcp dock-revoke <product>` ends a standing yes. On the CoreForged
  menu, turning on a product's "Claude may dock this when a task needs it"
  switch opens a terminal for your yes when one is missing. Until you give it, `coreforged_status` tells your
  assistant that the product is waiting for your yes.
- **A standing yes is signed, and one that can't be checked is held.** A
  standing yes that doesn't match its signature doesn't count until you decide
  about it. That can happen to a yes from an earlier version, to one given
  before the KeyRing first ran, and to one changed outside CoreForged. Run
  `coreforged-mcp dock-keep` to list what is held and keep it if you type `y`,
  so an agent may dock those products with no question. Run
  `coreforged-mcp dock-clear` to clear it, so your assistant needs a new yes.
  Keep a held yes only if you gave it.
- **Products that run as their own servers get only the values you approve.**
  Some products run as a separate server that the gateway passes calls to.
  `coreforged-mcp passthrough approve <plugin>`, which you run yourself, shows
  the variables that server would be given from your computer and passes them at
  each start only after your yes at your terminal. `coreforged-mcp passthrough
  revoke <plugin>` takes the approval back. The approval is signed and checked
  at startup, and it is held if a value turns into something that looks like a
  key. A restarted server gets only what your approval still holds, and its
  replies never carry the values you passed to it.
- **The KeyRing's master key lives in your operating system's keystore.** On
  Windows it is protected by DPAPI, on macOS it is in your login Keychain, and
  on Linux it is in the Secret Service, in place of a readable file beside the
  store. Where no keystore is usable, such as a Linux computer with no Secret
  Service running or a Mac with no default keychain, the KeyRing keeps the key
  in `~/.coreforged/keyring/.master_key` and logs a warning. The first run after
  you upgrade moves the key and sweeps the key backups that 1.5.1 made into the
  keystore too, and rotating the key keeps the old one off disk. To move your
  KeyRing to another computer, run `coreforged-mcp export-key <path>` to write
  the key to a passphrase-protected file, and `coreforged-mcp import-key <path>`
  on the other computer. The passphrase prompt is hidden; add `--show` to see it
  as you type (a real terminal only).
- **The KeyRing's own files are signed.** Your grants, host bindings, caller map
  and CLI adapters are signed, and an edit made to any of them outside
  CoreForged is refused until you sign them again with
  `coreforged-mcp keyring sign-control`, which you run yourself in PowerShell,
  cmd or macOS Terminal, never through an agent's shell.
  `coreforged-mcp keyring set-caller <name>` makes a name the default caller, the
  one a launch may name without asking. `allow-caller <name>` lets a launch that
  names it use its keys, for good or, with `--for` (`8h`, `30m`, `2d`), for a set
  time, and `revoke-caller <name>` ends that yes. All three run only in a real
  terminal.
- **Kits are signed.** `install-plugin` checks a kit's signature against
  CoreForged's release key, and each dock checks it again. The gateway loads a
  kit's modules from their signed source only, never from a bytecode cache, and
  warns you when a copy you installed would replace one that came with the
  gateway.
- **Each license counts websites and ad accounts.** A license includes a set
  number of websites for Digital Analytics Manager and Engine Optimization
  Manager, and a set number of Google Ads accounts for Paid Media Manager.
  CoreForged sets the limit, and it is subject to change. When they are all in
  use, the ones you have keep working and a new one can't start. A product counts
  a website by its host name the first time it works on it, once on every
  computer your license runs on: `www.example.com` and `example.com` are one
  website, a typed `localhost` isn't counted, and an IP address is. Paid Media
  Manager counts a Google Ads account the first time it works in it, and only
  accounts that run ads count. When a product starts something it hasn't
  counted, it checks in with CoreForged, and it checks in again when you use it
  30 days after its last check-in. A check-in waits at most five seconds. It
  sends your license's shard, the email you bought with, the product's name and
  a coded id for each new website or account, with when it was first used.
  Digital Analytics Manager never sends your Google sign-in, your keys or your
  reports, and Paid Media Manager never sends your Google sign-in, your account
  numbers or your campaign data. If your computer goes 44
  days without checking in, a new website or account waits until it connects
  once. Each product's install guide says how it counts.
- **Digital Analytics Manager stops at the steps that are yours.** A step that
  needs your own answer, such as who holds your Google keys, whether Google
  Cloud is part of your setup, whether your tag fired and whether your key
  events are counting, passes only on your answer or on a check DAM makes
  itself. Your assistant's say-so is not enough. DAM scans your site and reads
  GA4 Realtime before it asks you whether your tag fired. When a step is
  waiting, answer it in your AI app, on your CoreForged page or in your own
  terminal with `coreforged-mcp gate dam <step>`; the step's name is on its
  "Your turn" card. If you were partway through a journey before you upgraded,
  the steps you had finished that are yours wait again, and one question asks
  whether you did each one yourself; say yes and they count. The dashboard has a
  new Cart & Commerce tab. Paid Media Manager has the same gate tool, and its
  journey counts a step that is yours only on your recorded answer.
- **Every tool failure says what kind it is.** A failure from the gateway or the
  KeyRing now carries a category and a flag that says whether trying again can
  help, so your assistant knows what to do next. A failure from a docked
  product passes through under its own name, marked as the product's words and
  not the gateway's. When a tool stops on a fault nobody expected, the answer
  says it may not have finished its work, and the details go to the server's
  log, not into the answer.

### Changed

- **One version for every product.** Digital Analytics Manager moves from 0.2.1
  to 1.5.2, Paid Media Manager from 0.3.0 to 1.5.2, Engine Optimization Manager
  from 0.1.1 to 1.5.2 and the KeyRing from 1.5.1 to 1.5.2, so the gateway and
  every product you own are on the same number. Digital Analytics Manager and
  Paid Media Manager used to need gateway 1.4.0 or later; all four now need
  1.5.2.
- **A product your project's `.mcp.json` names docks at start only with your
  standing yes.** When `COREFORGED_PLUGINS` or a loadout in `.mcp.json` names a
  product you have claimed, the gateway docks it at start only if you have given
  a standing yes for it. Without one, the product isn't docked, and
  `coreforged_status` says it is waiting for your yes. `coreforged-mcp call`
  follows the same rule. The KeyRing still docks at start, and plugins that
  aren't your claimed products, and proxied plugins with their own approval,
  work as before. If your `.mcp.json` already names a product, give its yes once
  after you upgrade: on the CoreForged menu, turn on the product's "Claude may
  dock this when a task needs it" switch, which opens a terminal for your yes, or
  run `coreforged-mcp dock-allow <product>` in your own terminal. You change
  nothing in `.mcp.json`.
- **Every prompt that asks for your yes clears typed-ahead input first.**
  `dock`, `dock-allow`, `dock-revoke`, `dock-keep`, `dock-clear`, `passthrough
  approve` and the activation question each throw away anything typed before
  they ask, so a "y" queued ahead can't answer for you. If the gateway can't
  clear it, it doesn't ask and takes no yes.
- **An activation is spent only on your own yes, and at most once per install.**
  For a product that asks for a license key, `install-plugin` checks the key and
  then asks before it uses one of the key's activations. If you don't type yes,
  nothing is activated and the install says how to activate later, and
  `coreforged_status` says so too. The record of an activation is written whole,
  kept private to your account, kept per key, and spent under one lock. None of
  the kits in this release asks for a license key; this applies to a product
  that does.
- **`install-plugin` checks the whole download before it changes anything.** It
  refuses, with a line of its own and exit status 1, a zip whose plugin or skill
  name would leave its folder, a name with a hidden character, a Windows device
  name such as `CON` or `NUL`, a zip it can't read, and an entry that is
  encrypted or uses an unsupported method. Nothing is written until every check
  passes. No line prints a raw name, your key or a path in your home folder, and
  a missing license key is asked for at a hidden prompt.
- **If your disk refuses one of a product's skills, `install-plugin` finishes
  and says which and why.** After the product itself installs, a skill that
  can't be written no longer stops the install. `install-plugin` exits with
  status 0 and names each skill that wasn't installed with a plain reason, such
  as that the disk refused it (permission denied) or is full.
- **Keys are cut from what a product says and from the gateway's own errors.**
  The gateway cuts anything that looks like a key, and leaves `[cut]` in its
  place, out of what a proxied product says, in its words and in its structured
  results, and out of the gateway's own error messages. It reads the layouts
  keys turn up in: `NAME=value` lines, headers, URLs and connection strings,
  JSON, YAML, TOML and INI lines, XML settings, command-line flags and wrapped
  commands. The layouts it doesn't catch are under Known limits.
- **A product's words are marked as its own.** A product's error or reply can no
  longer speak as the gateway. Unseen characters are stripped from what a
  product says, a reply to a request the gateway never sent is stopped, and the
  product starts afresh on the next call.
- **Digital Analytics Manager's dashboard writes only where it should.** The
  dashboard keeps your data inert in its page, a named output path must end in
  `.html`, and a file that no dashboard made is replaced only when the call says
  so with `overwrite_external`, keeping the old file as a `.bak` copy. The
  dashboard never writes into `~/.coreforged`.
- **The words you read were reworded, and the release uses US spelling.**
  Prompts, status lines and error messages were reworded in plain words, and the
  release says "license".

### Fixed

- **A refused request no longer reads like an empty result.** When a service
  refuses access, the answer says so, in place of an empty result. A read that
  fails for a moment is sent once more, and the answer says it was; a write that
  was delivered is never sent twice. A host name that can't be looked up just
  now is refused as a passing problem, with a line telling you to try again in a
  moment, in place of a host that isn't public.
- **Digital Analytics Manager caches only a 403 or a 404 from the Google
  Analytics Admin API, and says it ran no report.** Other answers are no longer
  kept as if they were final.

### Known limits

These are the limits we know about in 1.5.2. Each says what happens, when it
matters and what you can do now.

- **Importing the gateway, or running `coreforged-mcp status`, starts a gateway
  of its own.** Loading the gateway's code starts it. So `coreforged-mcp status`,
  which is meant to report without starting the server, starts one beside the
  gateway that is already running, and so do `coreforged-mcp passthrough`, the
  commands that give a dock yes, and any program that imports the gateway under
  your account. The second gateway checks your product licenses, docks the
  KeyRing and starts your proxied products' servers a second time, in a process
  nobody is watching. It does what the first one does on its first run,
  including moving the KeyRing's master key into the keystore if that hasn't
  happened yet. It spends no activation. It matters when your assistant or a
  script runs one of these while your gateway is running. To see what is
  docked, ask your assistant to call the `coreforged_status` tool, which reads
  the gateway that is already running, in place of running `coreforged-mcp
  status`. Run the dock and passthrough commands yourself, only when you mean to,
  and don't ask a script or an assistant to import the gateway's code under your
  account.
- **A license check that raises still docks the product.** If the license check
  fails in an unexpected way, for example because the license service answers
  with something the gateway can't read or the connection drops partway through
  the answer, the gateway logs the error and docks the product anyway. This was
  true in 1.5.1 too. It matters only when the license service misbehaves, and
  the cost falls on CoreForged, not on you: your product keeps working. There is
  nothing for you to do.
- **The code that writes a standing yes, and the code that spends an activation,
  don't check for a terminal.** The prompts that ask for your yes ask only at a
  real terminal, but the code underneath that records a standing yes or spends
  an activation doesn't check for a terminal itself. A program running under
  your own account could write a signed standing yes, or spend an activation,
  without you typing anything. A program that sets up a terminal of its own can
  also imitate the yes you type. It matters only when something you don't trust
  is already running as you; such a program can get past any check CoreForged
  makes inside its own process, so this is a second line of defense, not the
  first. Run only commands and scripts you trust under your account, look at the
  "Claude may dock this when a task needs it" switches on the CoreForged menu
  from time to time, and end
  any standing yes you didn't give with `coreforged-mcp dock-revoke <product>`.
- **A damaged plugin file is caught late.** `install-plugin` checks a download's
  structure before it changes anything, but a stored plugin file whose checksum
  is wrong shows up only when the file is unpacked. For a product that asks for
  a license key, that comes after the question that offers to use one of the
  key's activations. If you type yes and the file then proves damaged, the
  install stops and that activation is used. It matters only for a product that
  asks for a license key and an activation when you install it, and only with a
  damaged download. None of the kits in this release asks for a license key, so
  you won't meet this with them. If a download was interrupted or looks wrong,
  download it again from your purchase page before you install it, and if an
  install stops on a damaged file after you typed yes, download a fresh copy and
  install that.
- **One narrow instant in ending a standing yes.** When CoreForged can't write
  its standing-yes file safely while it revokes or clears a yes, or while it
  spends a one-time yes, it retires the file's signature so that no old copy can
  count again. Between the retire finishing and the next marker being written
  there is one instant in which a program that is in the middle of writing a yes
  could still sign one that counts. It is the gap between two adjacent steps
  with no file work between them, and closing it fully needs a lock that every
  writer shares, which the KeyRing doesn't have yet. It matters only if another
  program is writing a standing yes at the very moment you revoke or clear one.
  To be sure afterward, look at the product's switch on the CoreForged menu, and
  revoke again with `coreforged-mcp dock-revoke <product>` if it is still on.
- **A placeholder in one line.** In the rare case where CoreForged can't write
  its guard file while it ends a standing yes, the line that tells you to revoke
  it prints `<plugin>` where the product's name belongs. That happens in two of
  the commands that give or take back a yes, and it changes nothing but the
  look of the line. Read `<plugin>` as the product you were working on, and run
  `coreforged-mcp dock-revoke` with its name.
- **A few layouts of text still show a key.** The cut described under Changed
  doesn't catch these: a zero-width character inside the word `value` in an XML
  `<add key="..." value="...">` setting; a gap of more than 200 characters
  between a key's name and its value; YAML where a `name:` line is followed by a
  `value:` line; a Python dictionary printed as text, such as
  `{'name':'API_KEY','value':'...'}`; XML written as
  `<setting name="ApiKey"><value>...</value></setting>`; one particular `<add>`
  arrangement that has two key attributes; a value escaped five or more times; a
  key shorter than 16 characters after a word such as `Bearer`, in a field that
  isn't named for authorization; the colon form `Type: SecureString, Value:
  <secret>`; and a secret passed as the value of a Docker Compose `-f` or
  profile flag. It matters only if a product's output or an error message
  contains a secret in one of these layouts. Keep your secrets in the KeyRing,
  don't paste them into tool input or configuration text, and if a key does show
  up in output, treat it as exposed and replace it.

## [1.5.1] — 2026-10-26

Run `pipx upgrade coreforged-mcp` (or `pip install -U coreforged-mcp`). Engine
Optimization Manager 0.1.1 needs gateway 1.5.1 or later. Digital Analytics
Manager 0.2.1 and Paid Media Manager 0.3.0 work with this version, and each
still needs gateway 1.4.0 or later. Your keys, your claimed products and the
products you have installed keep working, and the files in `~/.coreforged/`
keep their names. Two folders can appear there, `backups/` and `logs/`.

### Added

- **Engine Optimization Manager is on your menu.** The CoreForged menu and
  `claim` know Engine Optimization Manager from the shard in its purchase
  email, so you can claim, download and install it as you do your other
  products. It docks through a loadout of its own, `eom`, which starts the
  KeyRing and Engine Optimization Manager together, and `claim` now names
  Engine Optimization Manager and Paid Media Manager by their full names.
- **`init --loadout` works on a setup you made first.** If you set CoreForged
  up with the KeyRing alone, `init --client <tool> --loadout eom` now adds the
  loadout and its caller to your `coreforged` entry, keeps a copy of the file
  as it was, and changes nothing else. An entry that already names a loadout
  is left as it is, and an entry `init` can't safely edit gets the lines to
  add yourself, with exit status 1.
- **A claim that stops leaves a log you can read.** When a claim on the welcome
  page stops, `~/.coreforged/logs/claim.log` keeps the time and a code for why,
  and never your shard, your email or a link. On macOS and Linux only you can
  read it. It starts again past 256 KiB and keeps one older copy as
  `claim.log.1`.
- **A warning under an ARM64 Python on Windows.** `claim`, `status` and `run`
  tell you, once and on the error stream, when they run under the ARM64 build
  of Python on Windows, because the encryption library the gateway needs has
  no current release for it. The warning gives the command to install the
  standard 64-bit (x64) Python, which Windows runs through its own emulation,
  and the command goes on. Under any other Python nothing shows.

### Changed

- **The gateway needs `cryptography` 50.0.2 or later.** It asks for that on
  every system, because 46.0.7 and earlier miss a security fix that came in
  50.0.0.
- **`init` keeps its copy of your project's config in your home folder.** When
  `init` edits your project's `.mcp.json`, `.cursor/mcp.json`,
  `.vscode/mcp.json` or `.zed/settings.json`, the copy of the file as it was
  now goes under `~/.coreforged/backups/<tool>/`, not beside it, so a
  `git add .` can't pick up a copy that holds every server's keys. The copy's
  name carries your project's folder name and a short code for its path.
  Claude Desktop's and Codex's copies stay beside their files.
- **`init` stays inside your project.** If `.mcp.json`, `.cursor`, `.vscode`
  or `.zed` in your project is a link that leads outside it, `init` writes
  nothing there, says why and gives you the entry to add yourself, with exit
  status 1. A link that stays inside the project is written through, so it
  stays a link.
- **The package's links and the welcome pages go to public pages.** The
  gateway's PyPI page links `https://coreforged.com/products/` and the
  KeyRing guide at `https://coreforged.com/products/keyring/guide/`, in place
  of the repository, which is private. The welcome pages drop their GitHub
  button to the repository.
- **`claim` says what to do with a `.zip` download.** When `claim` finds no
  guidebook to decrypt, it now adds the two ways to decrypt a product that
  downloads as a `.zip`: run `claim` from the folder you unzipped it into, or
  name the `.zip` after `--path`.

### Fixed

- **The key sweep leaves the KeyRing's own files alone.** A sweep of your
  folders for API keys no longer walks into `~/.coreforged`, and never offers
  a file named `.master_key`, which locks the KeyRing and doesn't belong in it.

## [1.5.0] — 2026-10-20

Run `pipx upgrade coreforged-mcp` (or `pip install -U coreforged-mcp`). Digital
Analytics Manager 0.2.1 and Paid Media Manager 0.3.0 work with this version,
and each needs gateway 1.4.0 or later. Your keys, your claimed products and the
products you have installed keep working, and the files in `~/.coreforged/`
keep their names. If you use the `full` loadout, rely on the copy of Digital
Analytics Manager that earlier wheels carried, or reach a product's key through
a `*` or default grant, read Changed first.

### Added

- **Products dock when a task needs them.** With no loadout the gateway starts
  with the KeyRing alone, and Claude docks a product you have claimed and
  installed when a task needs it, with no restart, through the new
  `coreforged_dock` and `coreforged_undock` tools. It docks one only with your
  yes, given when it asks or on your CoreForged menu, and once you tick "Don't
  ask again for this product" it docks that product without asking until you
  turn that off on the menu.
- **The CoreForged menu, which Claude opens for you.** It is a page on your own
  computer, behind a one-time link, where you paste the shard from your email
  and the product is claimed, downloaded and installed. It lists every product,
  the ones you don't own greyed out, docks and undocks your own, and keeps your
  email on file, encrypted and never on the KeyRing; `coreforged-mcp welcome`,
  `coreforged-mcp email` and `claim` with no shard open it too.
- **`init` asks which app.** At a terminal, `coreforged-mcp init` with neither
  `--client` nor `--print` asks whether to set the gateway up for Claude Code
  (this project), Claude Desktop or both. Scripts and agents are never asked
  and get what `init` has always done, and the first-run welcome names both
  apps' commands.
- **A Claude Desktop extension for Windows (x64) and Apple Silicon Macs.**
  `coreforged-1.5.0.mcpb` installs CoreForged in Claude Desktop with no
  terminal, and its gateway starts with no loadout, so your products dock when
  a task needs them. CoreForged is made for AI-capable computers, and it is
  tested and verified on Apple Silicon Macs and 64-bit Windows PCs. On other
  machines, such as Intel Macs and Windows on ARM, results are unpredictable.
  Your agent may well find its way around what comes up, but those machines
  aren't tested.
- **Run the gateway's tools from a terminal.** For an agent with a shell and no
  MCP connection, `coreforged-mcp tools` lists them and
  `coreforged-mcp call <tool> '<json>'` runs one, as the `coreforged` entry in
  your project's `.mcp.json` sets the gateway up. Every ledger line now says
  whether its call came over MCP or from the command line (`route`).
- **`run` and `status` take `--loadout`.** `run --loadout <name>` starts the
  gateway with that loadout and the caller it declares, and
  `status --loadout <name>` shows what that loadout would dock.
- **`init --client` writes into your app's own config.** It takes
  `claude-code`, `claude-desktop`, `zed`, `cursor`, `vscode` or `codex`, merges
  the `coreforged` entry into that app's file in its own format and keeps a
  backup, and `--print` shows the entry and where it belongs without writing
  anything.
- **`init --caller` names the caller your keys are granted to.** It sets that
  name in the `coreforged` entry, a new one or one already there, and the
  Desktop extension has an optional Agent name setting for it.
- **Each product uses only its own keys.** The gateway runs each docked
  product's tools as that product's own KeyRing caller, `dam` or `pmm`, and
  only while it is docked, so a product reaches only the keys granted to it.
  `guides/keyring/PRODUCT_KEYS.md` sets out the rules.

### Changed

- **The guides take their RefinedWisdom names.** The KeyRing guide in the wheel
  is `guides/keyring/CFKR_RefinedWisdom1.md`, Digital Analytics Manager's is
  `DAM_RefinedWisdom1.md` and Paid Media Manager's is `PMM_RefinedWisdom1.md`,
  each opening with its RefinedWisdom™ title. `claim` and `decode` open these
  names, as every gateway from 1.4.0 on does, and the older names still open.
- **The wheel carries the KeyRing and the gateway alone.** Digital Analytics
  Manager's files are no longer in it, so each product comes from your
  CoreForged menu or its download. A loadout that names a product you haven't
  installed starts without it, and `coreforged_status` and `setup --plugin` say
  so.
- **The `full` loadout is gone.** A gateway started with it starts as one with
  no loadout does, and `coreforged_status` names the loadout it couldn't find.
- **A `*` or default grant no longer reaches a product's key.** A product's key
  serves that product's own tools and a caller granted it by its exact name,
  and a product with no grants of its own gets none of `_default`'s.
- **A plugin docks all of its tools or none.** If one of its tool names is
  taken, or begins `keyring_` or `coreforged_`, none of them docks, and
  `coreforged_status` says why. Each product now loads as a package of its own,
  and docked tools keep their MCP annotations, such as read-only hints.
- **The gateway needs `mcp` 1.19.0 or later.** It now requires
  `mcp[cli]>=1.19.0`, the first release of the MCP SDK with the tool metadata
  it reads.
- **"Restart Claude", for Claude Desktop too.** The KeyRing guide, the README
  and the gateway's own lines say "restart Claude" where a step isn't Claude
  Code's alone, and the guide says Claude Desktop asks once for each tool, the
  first time Claude uses it.

### Fixed

- **`identity.json` is readable by its owner alone.** On macOS and Linux the
  gateway writes `~/.coreforged/identity.json` owner-only, and makes an older
  copy that other accounts could read owner-only the first time it reads it.
- **`claim` no longer sends you for a `.gbk` you don't need.** When the folder
  holds a guide locked for another purchase, `claim` names it as skipped and
  gives no download advice.
- **A loadout profile that isn't an object is skipped.** A profile in
  `~/.coreforged/loadouts.json` that isn't an object is named once on stderr;
  it made `status` and the loadout list fail, and stopped a gateway started
  with it.
- **A first-run welcome that can't be noted no longer stops a command.** Where
  the home folder can't be written, as for an agent kept to its project, the
  command goes on and the welcome shows again next time.

## [1.4.1] — 2026-10-12

Run `pipx upgrade coreforged-mcp` (or `pip install -U coreforged-mcp`). Nothing
in `~/.coreforged/` changes name, and your keys and claimed products keep
working.

### Changed

- **`status` names an out-of-date copy of a product.** `coreforged-mcp status`
  and the `coreforged_status` tool name the copy, what it blocks and where the
  update is, whether or not it is loaded. When a copy you installed is in use
  and this gateway bundles a newer one, they say that too.
- **`claim` counts only the guidebooks it can open.** A file in
  `~/.coreforged/guides/` that opens for no product you have claimed is named
  with its path, and claim leaves it alone.
- **`keyring remove` drops a caller left with no keys.** It says so, and
  `keyring_remove_secret` lists such callers in `callers_removed`. A caller
  stays when a default grant would otherwise give it keys.

### Fixed

- **The gateway reports its own version.** `coreforged_status` and both MCP
  handshakes report this package's version.
- The standalone decoder's help names `coreforgedmcp-keyring` as its example
  product slug, a decode warning has one full stop, and the startup log shows
  the product's display name.

## [1.4.0] — 2026-10-12

Digital Analytics Manager 0.2.0 and Paid Media Manager 0.2.0 work with this
version as they are. Run `pipx upgrade coreforged-mcp` (or `pip install -U
coreforged-mcp`). Your keys, your claimed products and the products you have
installed keep working, and the files in `~/.coreforged/` keep their names.

### Added

- **`coreforged-mcp keyring remove <name>` takes one key off the KeyRing.** It
  removes the key's value, its entry in the manifest and its grants, and leaves
  every other key where it is. Give the key's exact name: a name with a space or a
  wildcard is refused and removes nothing. So is a license record (the names
  that start `identity-shard` or `identity-product`). The refusal points you to
  `coreforged-mcp unclaim` instead. If a master key rotation left copies of the
  store in `~/.coreforged/keyring/backups/`, `keyring remove` tells you, because
  those copies can still hold the key. Restart the gateway afterwards.
- **The KeyRing has a seventh tool, `keyring_remove_secret`, that does the same
  for an AI agent.** The agent needs a grant that names the key: a wildcard grant
  lets an agent use a key, not remove it. The KeyRing writes every removal to
  the checkout ledger, and the owner at a terminal keeps `keyring remove`.
- **`coreforged-mcp keyring bind <secret> <host>` binds a secret to the hosts
  you name.** Add `--custom` for a service KeyRing does not know. It does what
  `python -m coreforged_mcp.plugins.keyring.hostbind_cli bind` does, with the
  same checks and messages, and it works under pipx, where `python -m` can't
  find the package. `keyring bind` and `keyring unbind` refuse a manifest they
  can't read or write in one line, where `python -m` shows a traceback.
  `coreforged-mcp keyring unbind <secret> <host>` takes a host off again, and
  `unbind <secret>` clears the binding.
- **The store records its format version.** A KeyRing that meets a store a newer
  KeyRing wrote says so and tells you to update the gateway. It leaves the store as
  it is and never calls it a lost key. `keyring add`, `keyring remove`, `claim`,
  `unclaim`, `consolidate`, the setup wizard, `decode` and the KeyRing's tools all
  do this; `decode` goes on with the shard saved in `identity.json` and says so.
- **Two programs can no longer overwrite each other's keys.** Every write to the
  store (`keyring add`, `keyring oauth`, `keyring remove`, `claim`, `unclaim`,
  `consolidate` and the setup wizard) takes a lock, reads the store again and
  changes only the keys it was asked to change, so a key stored during a
  rotation is kept. `rotate-key` holds the same lock from start to finish, so a
  key stored while it runs waits and is kept. A write that would drop a key
  nobody named is refused. If another KeyRing process holds the lock, the
  command says so, writes nothing and can be run again.
- **The gateway's and the KeyRing's files carry their product's prefix:**
  `cfmcp_` in the gateway and `cfkr_` in the KeyRing, so none is mistaken for
  another product's or a client's. Nothing you type changes. The old import
  names (`coreforged_mcp.gateway`, `coreforged_mcp.cli`,
  `coreforged_mcp.plugins.keyring.intake` and the rest) still work and reach the
  renamed module itself. So do `python -m coreforged_mcp.gateway` and a plugin
  that imports the gateway by its old name while it docks.
- **A notice when an update leaves old files behind.** If files from an earlier
  release sit beside the current ones, `coreforged_status` gains a `stale_files`
  entry and the gateway logs a warning that names the files, the folder and how to
  clear them. It deletes nothing.
- **`claim` and `decode` find a guide by more names than `GUIDE.md`.** At the
  top of a folder or zip they take `GUIDE.md`, `KeyRing_Guide.md`,
  `DAM_Guide.md` and `PMM_Guide.md`, and the RefinedWisdom guides:
  `RefinedWisdom.md` and `RefinedWisdom<N>.md`, with or without a product
  prefix such as `KeyRing_`. Capitals don't matter. Files under `journey/` and
  `.gbk`, `.guidebook` and `.seidrbook` files are found as before. A file with
  any other name is still left alone.
- **`claim` and `decode` open guides locked with AES-256-GCM, and still open
  the older ones.** The key comes from your shard and the product, through
  HKDF-SHA256. The lock also covers the file's source name and watermark, so
  altering either of those lines or the locked text makes the guide fail to
  open. It stays as it was. `claim` and `decode` report it as a wrong shard.
  Windows line endings and a byte-order mark change nothing. With several
  products claimed, a line in the file says which product's shard opens it,
  so nothing is decrypted to choose.

### Changed

- **`setup --plugin` runs the copy with the higher version.** When you have
  installed a product and the gateway ships its own copy of it,
  `coreforged-mcp setup --plugin <name>` runs the setup of the copy whose
  `plugin.json` version is higher (the installed one when they are equal) and says
  so when that is not the one you installed. Docking does not change: the copy you
  installed keeps docking, with its upgrade notice, so nothing you own stops
  working. The KeyRing always runs the one that ships with the gateway.
- **`decode` opens each guide with the shard of the product it was made for.**
  In 1.3.0 it used one shard, the one for the product you claimed last, so
  another product's guide failed to decrypt and `--product` paired that same
  shard with the product you named. Now `decode` reads one record for each
  product you claimed, from `identity.json` and the KeyRing store. Each guide
  gets the record whose key opens it. `decode` chooses by the guide's
  check value, so it decrypts nothing to choose, and the order you claimed in
  doesn't matter. A folder or zip goes file by file. One that holds two
  products' guides opens both, and a file made for a product you haven't
  claimed stays as it was, with no `WARNING`. `--product` uses that product's
  own shard. `--shard` on its own decodes as the product the shard belongs to.
  The decoder run by itself chooses the same way. Without `identity.json`, the
  KeyRing store's records are enough. Given `--product` alone, `decode` refuses
  a product you haven't claimed, in one line, before it decrypts anything. When
  nothing in a folder opens, the hint lists the products you claimed instead of
  naming one as this machine's stored identity.
- **`consolidate` adds to the manifest and never drops an entry.** A run adds or
  updates the entries it found and keeps every other entry, so keys you added with
  `keyring add` stay listed. It exits 1 whenever it refuses, so a script can tell.
- **Refusals now name a next step.** A manifest `consolidate` can't use is
  refused with "Fix <file>, or move it aside, then run consolidate again", and a
  dry run says a real run would be refused instead of "would write". If the
  system won't let the KeyRing replace a store, the message says another program
  may have it open, and that nothing was changed. `unclaim` takes the shard off
  the KeyRing before it clears `identity.json`, so a refused write leaves both
  as they were. An out-of-date Digital Analytics Manager that can't read its
  keys because of a name clash says so in `coreforged_status` and sends you to
  the download.
- **`decode` exits 1 when a guide fails to decrypt.** That holds for one file, a
  folder or a zip, and for the decoder run by itself (`python -m
  coreforged_mcp.cfmcp_guidebook_decode`). They exited 0 on a wrong shard, which
  let a script or an AI assistant take a failed decode for a good one. A folder
  run that leaves any file encrypted still exits 1.
- **The KeyRing guide in the wheel has new notes for owners and AI
  assistants.** It adds that copies of the store in `backups/` after a master
  key rotation can still hold a key you removed, and its PyPI install lines ask
  for 1.4.0 or later. Its note to AI assistants asks them to use the guide to
  do the work for you, and not to explain how the guide was made. In this copy
  each AI-Assisted section is a notice; your own copy opens them once you run
  `coreforged-mcp claim <shard>` in its folder. The note still forbids
  decoding, reproducing, paraphrasing or sharing those sections. The license
  notice after it now reads "You can use this in your system." The closing
  Important Notice is gone. It also teaches `coreforged-mcp keyring bind` in
  place of a domain allowlist that no request reads, and warns that an agent
  that can read `~/.coreforged/` can decrypt every key without KeyRing.
- **The README's KeyRing section says what the code does.** It no longer says
  requests are kept to an allowlist of domains. A service KeyRing knows always
  goes to its own API host, whatever URL the agent passes. Any other service
  needs a secret you mark custom and bind to exact hosts, and KeyRing reaches
  those hosts only over https. The `allow-domain` and `list-domains` rows say
  that neither changes where a secret can go. The section says KeyRing's tools
  keep your keys out of the conversation, and where that stops: an agent that
  can read files in `~/.coreforged/` can decrypt the store without any KeyRing
  tool. Keep your agent and its file tools out of that folder.

### Removed

- **The built-in `cloudsql` CLI adapter is gone.** It ran scripts for
  CoreForged's own infrastructure, which a buyer's machine doesn't have.
  `keyring_run_cli` now ships with no adapter of its own. The adapters you write
  as JSON files in `~/.coreforged/keyring/cli_adapters/` work as before. If you
  used `cloudsql`, you can write it as one of them under the same name.

### Fixed

- **`claim` no longer sends you for a `.gbk` file after it has unlocked your
  guide in place.** The "No guidebook files found" advice still appears when
  `claim` found nothing to unlock.
- **A guide that `claim` or `decode` unlocks in place keeps its line endings.**
  On Windows, a guide with Windows line endings came out with a blank line
  between every line.
- **`claim` unlocks the guides of every product you have claimed.** It used to
  try only the shard you were claiming. A guide for a product you claimed
  earlier stayed locked, and `claim` printed a `WARNING` for it. Now any
  `claim` opens such a guide with that product's shard, in the folder it scans
  or in `~/.coreforged/guides/`. A guide made for a product you haven't claimed
  is left as it is, without a `WARNING`, and named in the closing "Skipped"
  line as before.
- **A host that sends your key back no longer puts it in the conversation.**
  `keyring_authenticated_request` returned a host's response and error body as
  they came, so a host that echoed the key, such as an echo service you bound a
  custom key to, showed it to your agent. KeyRing now replaces the key there
  with `***REDACTED***`, in its plain, URL-encoded and base64 forms, as the
  Google Ads and Digital Analytics routes already did.
- **Unbinding every host by name no longer says "(no binding)".** The key was
  left with an empty host list, which refuses it for every host, and the message
  now shows `[]`. `unbind <secret>` with no host clears the binding.

## [1.3.0] — 2026-10-07

Released with Digital Analytics Manager 0.2.0, Paid Media Manager 0.2.0 and the
KeyRing guide 1.1.1. **Update this package before you install the new
products:** both stop at start on a gateway older than 1.3.0 and say so in one
line. Run `pipx upgrade coreforged-mcp` (or `pip install -U coreforged-mcp`).
Copies you already own keep running on this version.

### Added

- **Old copies of Digital Analytics Manager and Paid Media Manager keep running,
  with an upgrade notice.** A copy whose `plugin.json` doesn't declare the
  KeyRing (DAM 0.1.0 to 0.1.4, Paid Media 0.1.0) docks after the KeyRing and its
  tools answer. Its entry in `coreforged_status` says the copy is out of date,
  that the current version is a free download at
  https://coreforged.com/download or from the link in the purchase email, and
  how to install it. For DAM it also says why updating matters for your keys:
  that copy opens the KeyRing's store and decrypts every key on it itself.
- **While an out-of-date DAM is installed, the KeyRing takes no new key names.**
  `keyring add`, `keyring oauth google-ads`, `consolidate` (its dry run still
  reports) and the setup wizard's first key refuse with a message that names
  the free upgrade. Replacing the value of a key already on the KeyRing still
  works, so a token can be renewed and a key rotated. The KeyRing's MCP tools
  add no key, and reading, listing and using keys work as before.
- **Digital Analytics Manager 0.2.0 declares the KeyRing and checks its
  gateway.** The bundled plugin is 0.2.0. Its `plugin.json` says
  `"requires": ["keyring"]`, and on a gateway older than 1.3.0 it stops at start
  with one line: `DAM 0.2.0 needs coreforged-mcp 1.3.0 or later. Update it with:
  pipx upgrade coreforged-mcp`. Paid Media Manager 0.2.0, which ships as its own
  zip, makes the same check.

### Fixed

- **`claim` and `decode` can no longer rewrite a damaged guide.** They rewrite a
  guide file only when its whole encrypted envelope parsed and every section
  decrypted. A cut-off file, a file with a watermark line but no ciphertext, and
  a symlink are left exactly as they are; a refused scan (home folder, drive
  root, too many entries) changes nothing; a different `.md` beside a `.gbk` is
  kept once as `.md.bak`; rewriting a zip keeps its comment.
- **A KeyRing store that can't be read is refused everywhere.** `claim` reads
  `identity.json` as strictly as the store and writes nothing if either is
  unreadable; the KeyRing's writer never replaces a store it can't read, and
  mints no master key over one; the writes `claim`, `unclaim` and the plaintext
  migration make are one swap; a store the system won't replace gives a
  `Claim failed` line, not a traceback; and `consolidate` exits 1 when it
  refuses.
- **The KeyRing guide in the wheel no longer tells an owner to delete the store
  or the master key to remove one key.** It says to run
  `coreforged-mcp keyring --help`, use `keyring remove <name>` if it is listed,
  and otherwise leave the key in place and revoke it at its service. The guide
  is now generated from the one tracked guide. Guides in earlier releases still
  carry the old text.
- **The menu shown after a sweep, health check or rotation no longer suggests
  three tools that don't exist** (`keyring_expiration_check`,
  `keyring_provision` and `keyring_drift_detect`).
- **The wheel's modules no longer carry internal tracker, doctrine or path
  references**, and the decoder's docstring no longer calls its key derivation
  HKDF (it is a SHA-256 of the shard and product).

## [1.2.0] — 2026-10-04

The KeyRing learns Google Ads: a hidden prompt for short values, the OAuth
sign-in for desktop apps, and requests that carry a freshly minted token
instead of the stored one. It also closes the CLI-adapter hole tracked as
KEYRING-220 S-67. The `paid-media` loadout is here for Paid Media Manager,
which ships separately as a paid plugin.

### Added

- **`coreforged-mcp keyring add <name> --prompt`** takes a short value (a
  customer ID, for example) at a hidden prompt, so it never sits in a file,
  the shell history or the chat. It needs a person at a real terminal: piped
  input, NUL, a replaced stdin and mintty are refused, and on Windows the
  console mode is checked rather than trusting `isatty`.
- **`coreforged-mcp keyring oauth google-ads`** runs Google's sign-in for
  desktop apps (a loopback listener on 127.0.0.1 with PKCE, one request, and a
  time limit), and stores the refresh token straight into the encrypted
  KeyRing. Nothing prints it. `--testing` records the 7-day expiry Google
  applies while an External consent screen is in Testing.
- **Google Ads requests through the KeyRing.**
  `keyring_authenticated_request(service="google-ads",
  secret_name="cf-gads-refresh-token", ...)` mints a short-lived access token
  at Google's token endpoint and sends only that token to the Google Ads API.
  `{customer_id}` and `{login_customer_id}` in the endpoint are filled from the
  KeyRing after a 10-digit check. `login-customer-id` is sent only when a
  manager ID is on the KeyRing and granted. Access tokens live in memory only,
  and the ledger records the endpoint as written, never the IDs.
- **Four declared Google Ads names with format checks:**
  `cf-gads-oauth-client` (the Desktop app client's JSON),
  `cf-gads-refresh-token` (written only by `keyring oauth`),
  `cf-gads-customer-id` and `cf-gads-login-customer-id` (10 digits).
- **`coreforged-mcp init` writes `COREFORGED_CALLER`** from the loadout, so the
  gateway launches as the caller the loadout's plugins were granted to.
- **The `paid-media` loadout** (the KeyRing plus Paid Media Manager, caller
  `pmm`) and its menu entry. The plugin itself is not in this package.

### Security

- **CLI adapters run only what they should** (`keyring_run_cli`).
  - Programs that run arbitrary code are refused.
  - `twine`, `gh` and `npm` get a ceiling of subcommands, and redirect and exec
    flags are refused, abbreviations included.
  - A user's JSON adapter can narrow a built-in adapter but never widen it, and
    it can't name a declared secret.
  - The release path, `twine upload dist/*`, still works.
- **Google Ads developer tokens are retired.** Google sunset them on
  2026-09-09. The KeyRing refuses to store `cf-gads-developer-token` and never
  sends a `developer-token` header.

## [1.1.3] — 2026-10-03

Field-test wave two: the live-site ingest findings, the dashboard-registry
polish, and the discovery gaps the fixes surfaced.

### Added

- **`coreforged-mcp keyring add <name> --from-file <path>`** brings credential
  intake in as a first-class CLI subcommand: pipx installs no longer need the
  `python -m coreforged_mcp.plugins.keyring.intake` spelling (which still
  works, and the guides now show both).
- **DuckDB ships in the core install.** The DuckDB + HTML dashboard is the
  default path, so `duckdb` moved from the `[dashboard]` extra into core
  dependencies. The extra stays as an empty alias so existing install commands
  keep resolving.

### Fixed

- **A later discovery call can no longer erase recorded answers.** Every
  `dam_journey_discover` field is optional on every call; a blank value leaves
  the stored answer alone, so adding one answer later
  (`dam_journey_discover(dashboard_path="b")`) works without retyping the rest.
- **`gcp_available` and `site_platform` are real tool parameters now.** A
  WordPress buyer's platform answer opens the WordPress implementation step,
  and "no Google Cloud" sticks once given instead of being reset by the next
  call.
- **Unanswered discovery questions stay inert.** Steps gated on a question the
  buyer hasn't answered yet are excluded from progress counts, not counted
  against them.
- **Ingest reads JSON exports through files, with per-table status.** Each
  table reports loaded/empty/failed on real exports instead of failing
  silently.
- **Adopted dashboards refuse a default rebuild.** A dashboard registered from
  a site's own pipeline is never silently replaced; rebuilding it takes an
  explicit `overwrite_external=True`.
- **The dashboard registry records `adopted_at` separately from `built_at`**,
  so an adopted dashboard no longer claims a build time it didn't have.
- **`claim` skips quietly.** Directory scans collect non-matching files into
  one summary line; the explicit `decode <path>` command stays loud.
- **The install guide leads with pipx** on externally-managed Pythons,
  including `pipx ensurepath`, and the dashboard menu leads with DuckDB + HTML
  as the recommended default (Looker Studio offered, both supported).

## [1.1.2] — 2026-10-02

Field-test release: every finding from the first second-machine product test
(F-28 to F-46) that lives in the gateway, fixed the same day.

### Fixed

- **`init --loadout <name>`** writes the loadout environment block into the
  generated entry, replacing the hand-edited JSON step.
- **`install-plugin` installs bundled skills** to `~/.claude/skills/<name>/`
  (opt out with `--no-skills`) and prints what landed.
- **`decode` tells wrong-product from wrong-shard.** When the stored identity
  belongs to another product, it says so and names the candidates instead of
  blaming the shard.
- **A corrupt store surfaces cleanly through every keyring tool**:
  `keyring_authenticated_request` now answers with a clear error instead of a
  stack trace, matching `keyring_run_cli`.
- Internal example names in the keyring's help text and docstrings, and in the
  dashboard template, replaced with neutral ones.

## [1.1.1] — 2026-10-02

The first published version with both the 1.1.0 security fixes and a working
`claim`. **Upgrade is recommended for all installs**: on 1.1.0, `claim` targets
a retired endpoint and fails for every buyer.

### Fixed

- **`claim` reaches the live verification service again.** 1.1.0 shipped a
  retired endpoint; identity verification now targets the current host, with
  multi-product identity support (one claim per product, all listed by `status`).
- **`claim`/`decode` can no longer damage files.** The guide scan is restricted
  to known guide filenames at bounded depth, refuses home/root directories and
  oversized walks without an explicit `--path`, skips installed packages, writes
  atomically, and never rewrites a file whose envelope doesn't parse complete and
  decrypt valid.
- **A corrupt secret store is refused, never replaced.** An unreadable or
  undecryptable store now raises a clear error everywhere (claim, consolidate,
  the keyring tools); nothing is written, and a new master key is never created
  over an existing store.
- **`consolidate` on an encrypted store stays encrypted.** New secrets are
  encrypted through the same seam the keyring reads; the previous behavior could
  write additions in plaintext beside the encrypted data where no reader found them.
- **Buyer docs match the product.** A plain-language INSTALL, a `claim` that
  decrypts the purchased guide in place, and corrected command names throughout.

### Changed

- **The wheel keeps its 1.1.0 surface.** The digital-analytics plugin's extended
  modules ship only in the purchased download; the public package carries the
  same nine tools as 1.1.0. DAM plugin status reports when the extended tools are
  available. `dashboard` extra added (`pip install coreforged-mcp[dashboard]`).
- The source distribution no longer includes the test suite.

## [1.1.0] — 2026-09-27

Security release for the KeyRing plugin (KEYRING-220 S-64 + S-65). It closes the
request-path holes reported against the shipped keyring and binds every secret to
its host and its caller. It also adds `keyring_run_cli` (S-44), which runs a credentialed
CLI command through the product without any City code. **Upgrade is recommended for all
installs.** Keyring plugin version: 0.1.0 → 0.2.0.

### Security — where a secret can go (S-65)

- **A registered service now ignores a caller's `base_url`.** GitHub, Stripe,
  OpenAI, Anthropic, GA4, AgentMail, Polar, Linear and the other known services
  always use their own API host. Previously any caller could redirect a known
  service's request — and its credential — to an arbitrary URL.
- **Per-secret host binding.** A secret used on the generic (custom) path may be
  sent only to a host in its manifest `hosts` list (exact, or a single leading
  `*.` wildcard). A secret with no binding cannot be sent to a caller-chosen host.
  This replaces the previous global domain allowlist, under which any listed
  domain accepted any secret — including hosts where anyone can stand up an
  endpoint that reads request headers.
- **SSRF hardening.** The destination host is resolved and any private, loopback,
  link-local, reserved or metadata (169.254.169.254) address is refused. The check
  now resolves DNS rather than only matching literal private IPs.

### Security — who is asking (S-65)

- **Launch-bound caller identity.** The caller is set by the launch configuration
  (`COREFORGED_CALLER`, else `KEYRING_DEFAULT_CALLER`, else `default` with no
  grants), never by a tool argument. A `agent_id` / `did` / `agentmail_inbox`
  passed to a tool may only *agree* with the launch identity; a mismatch is refused
  and logged. Previously a bare `agent_id`/`agentmail_inbox` was taken at face value.
- AgentMail verification (when used) is exact and case-insensitive.

### Security — private keys (S-64, widened)

- **Private-key material never leaves on a caller path.** Any PEM `PRIVATE KEY`
  block, or JSON with a `private_key` field, is refused on the generic path and on
  any plain-bearer service; only a token-minting service (e.g. GA4) may use it,
  against its own host.
- **Signing keys never leave.** A secret whose manifest service is `git-signing`
  is refused on every request path. (The git-commit-signing *toolchain* itself
  remains in the internal City build; the product carries only the refusal.)

### Security — round-2 hardening (S-65 r2, independent Judge review)

- **Redirects no longer carry credentials.** Every outbound call routes through one
  no-follow opener (`safe_http`); a 3xx is returned as data, so a redirect from a
  bound host cannot forward the credential to an unseen host, including a private or
  metadata address.
- **Private-key material is refused on every path.** This product ships no
  token-minting adapter, so a service-account JSON or PEM key is never sent — the
  exemption is keyed on a dispatched minting adapter, of which there is none. This
  also stops the GA4 path from sending a raw service-account JSON as a Bearer token.
- **Host bindings are exact or a single `*.` wildcard**, not a suffix match:
  `example.com` no longer authorises `sub.example.com`.
- **The S-28 self-bootstrap is removed** from identity resolution: a claimed inbox is
  never verified with the keyring's own stored AgentMail key.
- SSRF unwraps IPv4-mapped IPv6 (`::ffff:127.0.0.1`) and fails closed on a DNS error.

### Security — round-3 hardening (S-65 r3, final Judge review)

- **Broader private-key detection.** PEM matching is case-insensitive and tolerant of
  extra whitespace, and covers `PGP PRIVATE KEY BLOCK`. JSON is decoded (BOM-stripped,
  unicode escapes resolved) and walked recursively for a `private_key` field (any case,
  `-`/`_`), a nested one, or a JWK private component (`kty` + `d`).
- **No secret in error text.** A failed request returns and logs only the exception
  class name; `str(e)` — which can echo a URL carrying a query-string secret, or a header
  value — is never surfaced. A multi-line secret that makes the HTTP client raise is
  caught the same way.
- **Endpoint and service validation.** An `endpoint` containing whitespace or control
  characters, which could smuggle a secret into a URL-parse error, is refused. The
  `service` name is likewise constrained.
- **https-only on the caller-directed path.** A custom secret's `base_url` must use
  `https`; an `http://` destination is refused. A malformed `base_url` is refused and
  ledgered rather than raising.
- **CGNAT and metadata ranges blocked.** SSRF now refuses anything that is not a global
  address, covering `100.64.0.0/10` (CGNAT/Tailscale, e.g. Alibaba's `100.100.100.200`)
  and the benchmarking/documentation ranges. An over-long DNS label fails closed.
- **A custom secret is refused a wildcard binding at send time**, not only in the CLI, so
  a hand-edited manifest cannot re-open the any-tenant hole.
- **`keyring_list_available` derives identity from the launch caller**, not the `agent_id`
  argument; passing `agent_id="_admin"` no longer enumerates every secret.

### Security: CLI bridging (S-44)

`keyring_run_cli` puts a secret in a subprocess's environment. It carries these guards:

- **The launch caller bounds every use.** The caller is `COREFORGED_CALLER` and must be
  granted the adapter's secret. An `agent_id` may only agree with the caller. A launch with
  no caller (`default`) and the admin principal are never served.
- **A caller-chosen script is refused, however it is spelled.** An interpreter runs only
  the scripts its adapter pins. A relative pin resolves against a root the operator names
  in the launch environment, never the caller's `working_dir`. The script must match the
  pin as written and with symlinks resolved, and it launches by the pin's absolute path.
  Inline code, `..`, interpreters given by path and `.cmd`/`.bat` shims are refused.
- **The secret reaches only the subprocess.** The command runs with `shell=False` in a
  sanitized copy of the environment: credential-looking variables and the KeyRing's own
  settings are removed. An adapter may not set variables that steer code (`PATH`,
  `PYTHON*`, `NODE_*`, `HOME`, proxies). Output is returned with the secret scrubbed.
- **Every call is ledgered.** A refusal writes a `denied` line with its reason. A run
  writes its checkout before it starts, and a `completed` line with the exit code
  afterwards. If the checkout line cannot be written, the command does not run.
- **Bounded.** The timeout is 1 to 3600 seconds, and it kills the command's whole process
  tree.
- **Key material goes only to pinned scripts.** A service-account JSON or PEM key may be
  injected only into a pinned script's environment. That is the one exception to "refused
  on every path" above, and the KeyRing itself still sends key material to no host. Signing
  keys (`git-signing`, OpenSSH) are refused.

### Added

- **`keyring_run_cli`** (S-44): run a CLI tool with a managed credential in its environment.
  This is the keyring plugin's sixth tool. `keyring_list_available` now lists the CLI
  services the caller may use (`cli_services`). Guide: `guides/keyring/RUN_CLI.md`.
- **CLI adapter registry.** It has one built-in adapter, `cloudsql` (ForgeMind Cloud SQL,
  secret `forgemind-<FORGEMIND_MACHINE>-sa-key`, scripts pinned under
  `KEYRING_FORGEMIND_ROOT`). You can add your own adapters as JSON files in
  `~/.coreforged/keyring/cli_adapters/` with no code change and no restart.
- **Key intake for a second machine:**
  `python -m coreforged_mcp.plugins.keyring.intake add NAME --from-file PATH --grant CALLER`.
  It encrypts the value into the store the server reads, records it in the manifest and
  grants it to the caller's principal. The value is never printed. Use `--replace` to rotate.
- **`hostbind_cli`** — a binding CLI so operators no longer hand-edit the manifest:
  `python -m coreforged_mcp.plugins.keyring.hostbind_cli bind <secret> <host> [--custom]`.
  It refuses a wildcard host on a custom secret, and it edits the manifest the server
  reads (see Fixed).

### Fixed (S-65 r4)

- **`hostbind_cli` edits the manifest the server reads.** The server reads
  `~/.coreforged/keyring/secret_manifest.json` first (where `consolidate` writes) and falls
  back to the plugin directory; the CLI always edited the plugin-directory copy, so on a
  consolidated install a `bind` changed a file the server ignored. Both now resolve the
  path through one shared function (`keyring_paths`).
- **The `auth_header` name no longer leaks into the query string.** With
  `auth_type="header"`, the header name was popped only after the URL was built, so it
  was also sent as a query parameter. It is now removed first.

### Changed

- Every refusal writes a `denied` line to the checkout ledger with a reason; no
  secret value appears in any message, log or ledger line (DC-1).

### Upgrade notes

1. Set `COREFORGED_CALLER` in each launcher that is not the default install; a
   customer install with no grants defaults to `default` and needs a
   `permissions.json` principal to use secrets.
2. Add a `hosts` binding to any secret used on a caller-directed path (a custom
   service, or supabase/discord) with the shipped CLI — do not hand-edit the manifest:
   `python -m coreforged_mcp.plugins.keyring.hostbind_cli bind <secret> <host> [--custom]`.
   Bind to the **exact** host, never a wildcard, for a custom secret. Unbound secrets are
   refused on those paths.
3. Stop passing `base_url` to override a known service; use a custom, bound secret
   for a genuinely different host. A caller-directed `base_url` must be `https`.
4. Route GA4 service-account / OAuth JSON through `service="ga4"`, not the generic
   path.
5. Keep `endpoint` and `service` clean: no whitespace or control characters in the
   endpoint, and a `service` name of lowercase letters, digits, `-` or `_`.

### Notes

- 1.0.0 was tagged in the working tree but never published to PyPI (latest
  published: 0.1.7). Publishing 1.1.0 is the maintainer's decision.
- The separate `keyring-coreforged` package under `products/keyring/` (0.1.0) was
  **not** updated; it predates these fixes and is recommended for retirement in
  favour of this bundled plugin. See the divergence report.

## [1.0.0] — unpublished

- KeyRing docs, access logging, and adversarial-review fixes (S-52/S-60/S-61/S-62/S-63).

## [0.1.7] and earlier

- Guidebook crypto fix, staging area, initial gateway + plugin system, keyring
  plugin, digital-analytics plugin. Published to PyPI.

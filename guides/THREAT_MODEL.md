# Threat model: the steps only the owner answers

> Draft for the owner's review sheet, 2026-11-19. Nothing here is final until the owner signs it off.

This covers the steps the gateway treats as consequential, because each one spends, deletes, or uses a key:

- running EOM's AI-answer tracker on the owner's own API keys (the spend question);
- removing a key from the KeyRing;
- turning a product's standing yes on.

## What the gateway relies on

A consequential answer counts only when it comes from the owner's own screen. That means one of three places:

- the AI app's own form;
- the menu page the gateway opened in the owner's own browser;
- the owner's own terminal.

An answer the AI passes in a tool call never counts as a yes, and neither does one it claims from the chat. The first answer the owner gives settles the ask everywhere. A second click, a reload or a replayed request takes nothing again.

## Accepted: an AI that drives the owner's browser

An AI the owner has let drive their browser, through a browser extension or a computer-use tool, can open the menu page the gateway opened for the owner. It can then click Yes on a step meant for the owner alone. The gateway can't tell that click from the owner's own, and **this is accepted**.

- The menu card doesn't refuse while such a browser permission stands.
- The owner's log records the answer as one given on the menu page.

## Accepted: a skip passed from the chat

A skip spends nothing, so the gateway takes a skip from the owner's own words in the chat, as well as from their screen. **An AI can pass a chat skip the owner never gave.** That is a limit of the rule that lets a skip come from the chat, and it is accepted.

- A chat skip sends nothing.
- It goes in the site's change log and the month's report as a skip given in the AI chat, never as one the owner made on their own screen.
- A chat skip never undoes a yes the owner already gave on their own screen.

## What an AI with file tools can still do

Some AIs can read and write files on the owner's computer without being able to run code as the owner.

**Such an AI can:**

- read and change the gateway's plain files: the journeys, the buyer's answers, each site's change log and the owner's log;
- delete those files, or reorder what is in them.

**It can't:**

- read the KeyRing's keys or the owner's log key. The operating system's keystore holds them: a DPAPI-protected blob on Windows, the Keychain on a Mac, or the Secret Service on Linux.
- make a consequential yes count. No file stands in for the owner's answer to a consequential step.

## What the owner's log catches

Every consequential answer adds an entry: a spend yes or skip, a key removal, a standing switch.

So does every refused attempt:

- an answer claimed from the chat at a consequential step;
- a replay of an answer already given;
- an answer for an ask that isn't open;
- a request already sent under a yes;
- a stale retry;
- a retry onto a record that couldn't be read;
- turning a standing yes on from a page that isn't the owner's own.

Each entry carries its number, a hash of the entry before it, and an HMAC under a key the keystore holds. The keystore also keeps the newest entry's number and hash. So each of these changes shows:

- a later edit;
- a deletion;
- a reordering;
- a deleted tail;
- a full rewrite by something that can write the file but can't read the keystore.

The check names the first broken entry and why, or says the log is whole. The menu page and the terminal sitting both show the result.

## What the log can't catch

- **Code that runs as the owner.** Something that can run code as the owner, not just read and write files, can read the keystore's key and head. It can then write entries that check out.
- **No keystore.** On a computer with no keystore, the log is a plain hash chain, and the check says it isn't anchored. A full rewrite by something that can write the file won't show.
- **Clicks from a browser-driving AI.** An answer an AI gave by driving the owner's browser is logged as the owner's own, from the menu page.
- **Anything outside CoreForged.** What never passes through CoreForged isn't logged at all, such as an AI using a key it got some other way.
- **Forged records.** A record forged in a file has nothing to refuse. The gateway never takes such a record as the owner's answer, so there is no refusal to log.

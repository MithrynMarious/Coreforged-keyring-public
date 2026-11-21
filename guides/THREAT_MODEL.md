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

An answer the AI passes in a tool call never counts as a yes, and neither does one it claims from the chat. On the owner's screen only the words the question names count: yes, skip or no. Anything else is asked again.

Text the AI passes is never shown on the owner's screen. Where it gave a recommendation, the question says only that the recommendation is in the chat.

The first answer the owner gives settles the ask everywhere. Each ask's card carries an id of its own, so a second click, a reload, or a request replayed from an earlier ask takes nothing.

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
- delete those files, or reorder what is in them;
- on Windows, delete the keystore's blob files in LocalAppData\CoreForged\Keyring. That includes the KeyRing's own keys, as well as the owner log's key. It can't read them, since they are DPAPI-protected, but it can remove them.

**It can't:**

- read the KeyRing's keys or the owner log's key;
- reach the owner log's head. That is its newest entry's number and hash, and the mark that the log was ever anchored. On Windows it lives in the registry, under HKEY_CURRENT_USER\Software\CoreForged\OwnerLog, which isn't a file. Elsewhere it lives in the Keychain or the Secret Service.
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

Only the owner's own page writes page entries.

Each entry carries its number, a hash of the entry before it, and an HMAC under the log's key. So each of these reads as broken:

- an edit;
- a deletion;
- a reordering;
- a cut tail;
- a full rewrite by something without the key;
- a deleted key or head, once the log was anchored;
- a log that can't be read, or a line in it that can't.

The check names the first broken entry, and says whether the entries after it still verify, so a second tampering further on shows too. The menu page and the terminal sitting both show the result.

When an event can't be written, both surfaces say that logging has stopped. A lock on the log's own lock file keeps two gateways, say in two AI apps, from giving two entries one number. The check walks the log again only when the log, its head or its key has changed.

## What the log can't catch

- **Code that runs as the owner.** Something that can run code as the owner, not just read and write files, can read the log's key and its head. It can then write entries that check out.
- **Deleting the key.** Deleting the log's key blob is caught, not prevented. The log reads broken, and logging stops: the gateway never mints a new key over entries an old one signed. Starting a new log is the owner's call, and nothing does it for them yet.
- **No keystore.** On a computer with no keystore at all, the log is a plain hash chain, and the check says it isn't anchored. A full rewrite by something that can write the file won't show.
- **A moved LocalAppData.** On Windows, where LocalAppData isn't under the user's own home, the head stays in the keystore's files with the key, which file tools can delete.
- **Clicks from a browser-driving AI.** An answer an AI gave by driving the owner's browser is logged as the owner's own, from the menu page.
- **Anything outside CoreForged.** What never passes through CoreForged isn't logged at all. A key used some other way leaves no entry.
- **Forged records.** A record forged in a file has nothing to refuse. The gateway never takes such a record as the owner's answer, so there is no refusal to log.
- **Details chosen by the AI.** An entry's detail can carry words an AI chose, such as a request's id, a step's name or a product's name. They are made visible and cut at 200 characters. They say what was asked, never who asked it.

## Paid Media's writes to Google Ads

Paid Media can build in the owner's Google Ads account, and remove what it built, through the KeyRing. Every real change to the account waits for the owner's yes, and the ring checks that yes before anything is sent.

- **The guarantee: nothing Paid Media does spends.** Everything with a status is created paused. The ring refuses a change that would set a status to enabled, accepts only the operations it lists (so billing, users and the account itself are out of reach), and makes no updates. Only the owner publishes, in Google Ads.
- **The approval.** The yes covers one exact batch. It is tied to a hash of the request body, so a body with one more operation, or one letter changed, is refused, and it counts once. It never comes from the agent: no tool takes an approval.
- **Accepted: two changes take effect the moment they are approved.** Removing something already published, and attaching negative keywords to a campaign that is live, change the account at once. Any of the owner's own channels can approve them: the AI app's form, the owner's terminal, or a page in the owner's browser once one ships (the ring accepts that source now, and nothing uses it yet). **This is accepted**, as decided on 2026-10-23. The approval's source is recorded, the list marks both kinds "takes effect now", and the ledger and Google's read-back after the change show what happened.
- **The limit.** An approval from the AI app's form trusts the app to show the form to a person. An app that lets the model answer its own form, a hook that answers forms, a pseudo-console or a driven browser could each reach a channel, and the ring can't tell that answer from the owner's. That cheating case is out of scope. The guarantee above does not rest on it: what Paid Media creates is paused, and only the owner publishes.

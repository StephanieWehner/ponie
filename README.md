# 🐴 ponie

### A Podcast-to-Tonie library manager

*(the name is **po**dcast + to**nie**)*

**ponie** downloads podcast episodes (and your own mp3s) into a local **library**
on your computer, and copies them onto your Toniebox **Creative Tonies** through
the official Tonie cloud. Every day it can put the newest episodes on and roll
the oldest off — while keeping every episode in your archive so **nothing is
ever lost**, and **never touching a Tonie you've marked off-limits**.

> **Not affiliated with Boxine / tonies®.** No hardware hacking, no custom
> firmware — ponie uses the same official Tonie cloud the tonies app uses.

---

## Contents

1. [Is this for me?](#is-this-for-me)
2. [How it works, in plain terms](#how-it-works-in-plain-terms)
3. [The words ponie uses](#the-words-ponie-uses)
4. [Install](#install)
5. [Set-up walkthrough (zero to episodes on a Tonie)](#set-up-walkthrough)
6. [What it does day to day](#what-it-does-day-to-day)
7. [Command reference](#command-reference)
8. [Running it automatically (cron)](#running-it-automatically-cron)
9. [Where your files live](#where-your-files-live)
10. [Troubleshooting](#troubleshooting)
11. [FAQ](#faq)
12. [Questions or problems?](#questions-or-problems)
13. [Related projects](#related-projects)

---

## Is this for me?

You'll want ponie if **all** of these are true:

- You own a **Toniebox** and at least one **Creative Tonie** — the kind you can
  record your own audio onto (often sold as a blank white "Kreativ-Tonie"). ponie
  cannot change the pre-recorded character Tonies; only Creative ones.
- You want a podcast (or several) to **keep itself fresh** on a Tonie — newest
  episodes on, oldest off — without doing it by hand in the app each week.
- You're comfortable running **one command in a terminal** occasionally. There is
  no graphical app; ponie is a command-line tool.

If you just want to put one file on a Tonie once, the official tonies app already
does that. ponie is for keeping Tonies **automatically topped up** and keeping a
**permanent archive** of everything.

## How it works, in plain terms

```
   podcast feeds ──┐
                   ├──►  ponie downloads into  ──►  your LIBRARY  ──►  uploads to
   your own mp3s ──┘        (a folder on your computer)              a Creative Tonie
                                                                      via the Tonie cloud
```

1. You tell ponie which **podcast** goes on which **Tonie**.
2. When you run `ponie sync`, it fetches new episodes into your local **library**
   and uploads the newest onto that Tonie, removing the oldest to make room.
3. **The removed episodes stay in your library** — a rolled-off episode can be put
   back any time, and your own recordings are never re-downloadable, so they are
   protected and never dropped.
4. Your child **presses the Tonie's ear for ~3 seconds** to make the box download
   the new content. (That's a Toniebox thing, not ponie — the box only fetches
   from the cloud when you press the ear.)

Nothing is uploaded anywhere except **your audio, to your own Tonie cloud
account**. The library and your settings never leave your computer.

## The words ponie uses

Three everyday terms show up in the commands. They are all **names you choose** —
there's nothing to look up.

| Term | What it means | Example |
|---|---|---|
| **podcast key** | A short nickname *you* pick for a podcast feed, so you can refer to it in commands instead of pasting a URL each time. | `maus` (for *Die Sendung mit der Maus*), `bedtime`, `dinos` |
| **tonie name** | A friendly name *you* give a Creative Tonie, so you don't have to type its long id. | `Bird` (for the blue bird Tonie), `Star`, `Dino` |
| **mode** | What ponie is allowed to do to a Tonie: `auto` (sync it daily), `ask` (report only, never write on its own), or `pinned` (**never touch it**). | a Tonie holding grandma's recordings → `pinned` |

So a command like `ponie attach maus --tonie Bird` reads as: *"put the podcast I
called **maus** onto the Tonie I named **Bird**."* You invent `maus` and `Bird`;
they're just labels.

## Install

**Which computers does it run on?** ponie is pure Python, so it works on **Linux**
and **macOS** out of the box. On **Windows**, the simplest route is **WSL** (the
"Ubuntu on Windows" Linux environment built into Windows 10/11) — install that,
open its terminal, and follow the Linux steps below exactly. ponie *also* runs in
native Windows Python; the only difference is you'd schedule the daily sync with
**Task Scheduler** instead of cron. It does **not** run on a phone or tablet — it
needs a computer with a terminal.

You need **Python 3.11 or newer**. Then:

```bash
pipx install git+https://github.com/StephanieWehner/ponie
```

`pipx` keeps ponie in its own isolated environment and puts the `ponie` command on
your PATH — this is the recommended way. If you don't have pipx:
`python3 -m pip install --user pipx && pipx ensurepath`.

Once installed, **`ponie` is a command you run from any folder** — there's no app
window, and you don't run it from inside a source directory. If your shell can't
find it right after installing, open a new terminal (or run `pipx ensurepath`
once so `~/.local/bin` is on your PATH).

(Plain `pip install git+https://github.com/StephanieWehner/ponie` also works if you
prefer to manage environments yourself.)

Optional: install **ffmpeg** only if you plan to import non-mp3 audio and want
ponie to convert it (`ponie import --convert`).

## Set-up walkthrough

From nothing to a self-updating Tonie. Copy-paste, top to bottom.

**1. Create your config and give ponie your login.**

```bash
ponie init
```

This makes a config folder (`~/.config/ponie/`) and a data folder
(`~/.local/share/ponie/`). Open the file it created at `~/.config/ponie/.env` and
fill in your Tonie account:

```ini
TONIE_USER="you@example.com"
TONIE_PASS="your-tonies-password"
```

> This is your **normal Tonie account password** — the same one you use in the
> tonies app. Tonies has no separate "app password". The file is readable only by
> you and is never sent anywhere except to log in to the Tonie cloud. If your
> account uses two-factor login, see [Troubleshooting](#troubleshooting).

**2. Check the login works.**

```bash
ponie login
```

It should say `Login works` and list your Creative Tonies. If not, the message
tells you exactly what's wrong (see [Troubleshooting](#troubleshooting)).

**3. See your Tonies and their ids.**

```bash
ponie list
```

Each Creative Tonie is shown with a long **id** (like `A1B2C3D4E5F60718`) and what
it currently holds.

**4. Tell ponie which Tonies to manage.**

Open `~/.config/ponie/tonies.toml` and add one block per Tonie you want ponie to
handle, pasting the id from step 3 and giving it a name you'll remember:

```toml
[[tonie]]
id = "A1B2C3D4E5F60718"    # paste from `ponie list`
name = "Bird"              # any name you like
mode = "auto"              # auto = sync it daily
max_minutes = 90           # keep it under 90 minutes of audio

[[tonie]]
id = "1122AABB33CCDD44"
name = "Star"
mode = "pinned"            # pinned = ponie will NEVER write to this one
```

> Every Tonie is **`pinned` (untouchable) unless you say otherwise** — including
> any you don't list here. You can't lose audio by forgetting to add a Tonie.

**5. Add a podcast and tie it to a Tonie.**

```bash
# give the feed a short key ("maus" here) and its RSS URL:
ponie add-podcast maus --url "https://example.com/maus/feed.xml" --max-sec 1800

# now put that podcast on the "Bird" tonie:
ponie attach maus --tonie Bird
```

(`--max-sec 1800` skips episodes longer than 30 minutes — optional.)

**6. Do a dry run, then the real thing.**

```bash
ponie sync            # shows exactly what WOULD change — writes nothing
ponie sync --apply    # actually uploads the newest episodes
```

Then press the Tonie's ear for ~3 seconds so the box downloads the update. Done —
your Tonie will now stay fresh whenever you run `ponie sync --apply`, or
automatically if you [set up cron](#running-it-automatically-cron).

## What it does day to day

```bash
ponie list                 # every Creative Tonie: what's on it, its mode
ponie podcasts             # your saved podcasts and which Tonie each is on
ponie sync                 # dry run: what a sync WOULD change (writes nothing)
ponie sync --apply         # actually roll newest episodes on / oldest off
ponie sync Bird --apply    # just the "Bird" tonie
ponie show Bird            # exactly what's on one Tonie right now
ponie library              # what's in your local archive
```

**Your own mp3s** (bedtime stories, recordings you made):

```bash
ponie import ~/Music/bedtime --collection bedtime --apply
ponie upload bedtime --tonie Star --apply
```

**Empty a Tonie safely** — removes only what your library could put back, so you
can never wipe something that exists nowhere else:

```bash
ponie wipe Star            # dry run
ponie wipe Star --apply
```

Anything that writes to a Tonie (`sync`, `upload`, `wipe`) is a **dry run by
default** and shows its full plan; nothing happens until you add `--apply`.

## Command reference

| Command | What it does |
|---|---|
| `ponie init` | Create the config + data folders and a login template. Run once. |
| `ponie login` | Check your Tonie login works. |
| `ponie list` | Every Creative Tonie: contents, mode, and its id. |
| `ponie show <tonie>` | The episodes on one Tonie right now. |
| `ponie name <tonie> <newname>` | Give a Tonie a friendly name. |
| `ponie known` | Podcast URLs you've jotted down but not activated yet. |
| `ponie podcasts` | Your saved podcasts and which Tonie uses each. |
| `ponie add-podcast <key> --url <feed>` | Save a podcast under a key. Options: `--name --min-sec --max-sec --tonie`. |
| `ponie attach <key> --tonie <tonie>` | Put a saved podcast onto a Tonie (sets its mode to `auto`). |
| `ponie detach <key> --tonie <tonie>` | Take a podcast off a Tonie (pins it if it was the last one). |
| `ponie sync [tonie]` | Roll newest episodes on / oldest off. Dry run unless `--apply`. `--max-new N`, `--unattended`. |
| `ponie import <folder>` | Bring your own audio into the library. `--collection --apply --convert`. |
| `ponie library [word]` | What the local archive holds (optionally search). |
| `ponie upload <what> --tonie <tonie>` | Put library audio onto a Tonie by hand. Dry run unless `--apply`. |
| `ponie wipe <tonie>` | Empty a Tonie of only what the library can restore. Dry run unless `--apply`. |

A `<tonie>` can be its name, a unique part of the name, or the start of its id.

## The three modes

Every Tonie in `tonies.toml` has a **mode** that decides what ponie may do to it:

- **`pinned`** — ponie will **never** write to it. The safe default; use it for any
  Tonie holding audio you recorded or loaded by hand. A Tonie you don't list at all
  is treated as pinned too.
- **`ask`** — ponie reports on it but never changes it on its own. You write to it
  only with an explicit `ponie upload`/`ponie sync <tonie>` command.
- **`auto`** — ponie keeps it synced (this is what `ponie attach` sets). The daily
  cron only ever touches `auto` Tonies.

## Running it automatically (cron)

To top your `auto` Tonies up every day, add a cron entry (`crontab -e`):

```cron
# every day at 17:00, sync the auto Tonies for the evening
0 17 * * *  "$HOME/.local/bin/ponie" sync --apply --unattended >> "$HOME/.local/share/ponie/logs/sync.log" 2>&1
```

`--unattended` touches **only `auto` Tonies** — `pinned` and `ask` are left alone.
A dated report is written to `~/.local/share/ponie/digest/`. See
[`examples/ponie.cron.example`](examples/ponie.cron.example) for a version with
notes. (`pipx` installs `ponie` to `~/.local/bin`; run `which ponie` to confirm.)

On **native Windows** there is no cron — use **Task Scheduler** to run
`ponie sync --apply --unattended` once a day instead. In **WSL** and on **macOS**,
cron works exactly as above.

## Where your files live

```
~/.config/ponie/
  tonies.toml          your Tonies: id, name, mode, minutes budget
  podcasts.toml        your podcasts: feed URLs + length/sort filters
  known_podcasts.toml  a personal address-book of feed URLs
  .env                 your Tonie login (readable only by you)

~/.local/share/ponie/
  library/             the downloaded audio archive + an index
  digest/              reports + pre-write snapshots
  logs/                run logs
```

Prefer everything in one folder (e.g. for a USB stick or a shared machine)? Put it
anywhere with `--data-dir /path` on any command, or set `TONIE_HOME=/path`.

## Troubleshooting

**`ponie login` says the login was rejected.**
Your `TONIE_USER`/`TONIE_PASS` in `~/.config/ponie/.env` are wrong, or your account
has **two-factor authentication** on — which this login method can't pass. Log in
once at my.tonies.com in a browser to check which. (There's no fix for 2FA yet; the
account has to use plain email + password.)

**`ponie login` times out or can't connect.**
A network problem, or the Tonie service is down. Your credentials weren't judged
either way — try again later.

**I ran `ponie sync --apply` but the Tonie didn't change.**
Press the Tonie's **ear for ~3 seconds** while it's on the box. The Toniebox only
downloads new content from the cloud when you press the ear — ponie can't make it
fetch.

**"The register is empty" / nothing syncs.**
You haven't added any Tonies to `tonies.toml` yet, or none are set to `auto`. See
[step 4](#set-up-walkthrough). Remember: a Tonie must be listed **and** have a
podcast attached to be synced.

**"refusing to write to <tonie>: … pinned".**
That Tonie's mode is `pinned` (or it isn't in `tonies.toml`). That's the safety
guard working. Change its `mode` to `auto`/`ask` in `tonies.toml` if you really
mean to write to it.

**An episode wasn't added — "outside 5–30 min" or similar.**
It fell outside the `min_sec`/`max_sec` limits for that podcast in `podcasts.toml`.
Widen them if you want it.

**`ponie import --convert` doesn't convert.**
Install **ffmpeg** and make sure it's on your PATH. Without it, files are imported
as-is (and non-mp3 audio may be rejected by the Tonie cloud on upload).

**`ponie: command not found` after installing.**
`pipx` puts it in `~/.local/bin`; run `pipx ensurepath` once and open a new
terminal, or call it by full path `~/.local/bin/ponie`.

## FAQ

**Is this official / will Tonies ban me?** It's an unofficial community tool that
uses the same cloud the app does, at a gentle, personal volume. Use your judgement;
there are no guarantees.

**Can it delete my recordings?** No — that's the whole design. ponie never removes a
chapter from a Tonie unless the exact audio is safely in your local library, and it
never touches a `pinned` Tonie at all.

**Does it work with the character Tonies (the figures)?** No. Only **Creative
Tonies** (the recordable ones) can be changed by anyone, ponie included.

**Where is my audio stored, and how big does it get?** In
`~/.local/share/ponie/library/`. It grows as episodes are archived; delete old
non-favourite episodes yourself if space is tight (nothing is deleted
automatically).

**How do I stop a Tonie updating?** Set its `mode` to `pinned` in `tonies.toml`, or
`ponie detach <podcast> --tonie <tonie>` to unlink the podcast.

**Can two Tonies get the same podcast?** Yes — attach it to each.

## Questions or problems?

If something's unclear or broken, please
**[open an issue on GitHub](https://github.com/StephanieWehner/ponie/issues)** — that
keeps answers in one public place where others can find them too. Please don't email.

**About support.** ponie is shared freely, in the hope it's useful — it's a personal
open-source project, not a product. It comes with **no warranty and no promise of
support** (see the MIT [LICENSE](LICENSE)): issues are read when time allows and may
or may not get a reply, and there's no obligation to fix, maintain, or help. You're
very welcome to use it, fork it, and send pull requests.

## Credits & related projects

ponie is built on **[tonie-api](https://github.com/Wilhelmsson177/tonie-api)** by
**Willi Meierhof** (MIT) — the library that does *all* the real communication with
the Tonie cloud (logging in, reading Tonies, uploading chapters). Without it there
would be no ponie: it is the foundation, and ponie is essentially a **library
manager and safety layer built on top of it**. Huge thanks. 🙏

Other projects worth knowing in this space:

- **[tonie-podcast-sync](https://github.com/alexhartm/tonie-podcast-sync)** by
  `alexhartm` — the closest sibling, and also built on `tonie-api`: it syncs podcast
  episodes to Creative Tonies. If all you want is "keep the latest few episodes on a
  Tonie," it does that cleanly. ponie differs by keeping a **permanent local
  library** (nothing is lost when it rolls off), letting you **import your own
  mp3s**, and adding **pinned/ask/auto** per-Tonie protection with
  dry-run-by-default writes.
- **[TonieToolbox](https://github.com/Quentendo64/TonieToolbox)** — a different
  layer: converts audio into the **TAF** format for **reverse-engineered** boxes via
  teddyCloud. For custom-firmware users, not the official cloud.

## License

MIT — see [LICENSE](LICENSE).

---

_Made with [Claude Code](https://claude.com/claude-code)._

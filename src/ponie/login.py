#!/usr/bin/env python3
"""Step zero for the Tonies: prove the login works before trusting anything
built on top of it.

Read only, writes nothing to the cloud or to disk. Two checks, in order:

  1. Ask login.tonies.com for a token directly, keeping the real response.
     The tonie-api library collapses every failure into one "check your
     credentials" message; this step exists so a wrong password, a network
     problem and a changed API all look different.
  2. Log in again through the tonie-api library - the exact path the rest of
     ponie takes - and list what the account holds. If step 1 passes and this
     fails, the library is what is broken, not your credentials.

Run it as:  ponie login
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

from . import paths

# Mirrors tonie_api/session.py. If the two ever disagree, step 2 is the one
# that tells the truth about what the rest of the scripts will do.
TOKEN_URL = "https://login.tonies.com/auth/realms/tonies/protocol/openid-connect/token"


def fail(msg: str):
    print(f"\nFAIL: {msg}")
    raise SystemExit(1)


def credentials() -> tuple[str, str]:
    user = os.environ.get("TONIE_USER", "").strip()
    pwd = os.environ.get("TONIE_PASS", "")
    if not user or not pwd:
        fail(
            "TONIE_USER or TONIE_PASS is empty. Put both in .env - it is the "
            "real Tonie cloud account password, the service has no application "
            "passwords. Nothing was tried."
        )
    return user, pwd


def check_endpoint(user: str, pwd: str) -> None:
    print(f"1. token from login.tonies.com for {user} ...")
    data = {
        "grant_type": "password",
        "client_id": "my-tonies",
        "scope": "openid",
        "username": user,
        "password": pwd,
    }
    try:
        resp = requests.post(TOKEN_URL, data=data, timeout=30)
    except requests.exceptions.Timeout:
        fail("timed out after 30s. Network, or the service is down. "
             "The credentials were not judged either way.")
    except requests.exceptions.ConnectionError as e:
        fail(f"could not connect: {e}\nNetwork problem. "
             "The credentials were not judged either way.")

    if resp.ok:
        if resp.json().get("access_token"):
            print("   ok, token received")
            return
        fail("HTTP 200 but no access_token in the reply. The login API has "
             "changed; the tonie-api library will not work until it is updated.")

    # The login service explains refusals in the body. Show its words rather
    # than guessing.
    try:
        body = resp.json()
        err, desc = body.get("error", ""), body.get("error_description", "")
    except ValueError:
        fail(
            f"HTTP {resp.status_code} with a non-JSON reply, which is not how "
            "this endpoint refuses a wrong password. The API has probably "
            "changed, or something between you and it interfered. "
            f"Reply starts: {resp.text[:200]!r}"
        )

    if err == "invalid_grant":
        fail(
            f"the service rejected the login: {desc or err!r}. Either "
            "TONIE_USER/TONIE_PASS in .env is wrong, or the account has "
            "two-factor authentication switched on, which this login method "
            "cannot pass. Log in once at my.tonies.com in a browser to see "
            "which."
        )
    fail(f"HTTP {resp.status_code}, error={err!r}, description={desc!r}")


def check_library(user: str, pwd: str) -> None:
    print("2. same login through the tonie-api library ...")
    from tonie_api.api import TonieAPI

    try:
        api = TonieAPI(user, pwd)
    except ValueError:
        fail("the library failed to log in even though step 1 succeeded. "
             "The library is what is broken, not your credentials.")

    # The library returns {} on any API error, which surfaces here as a
    # validation error rather than an HTTP status. Same conclusion either way.
    try:
        me = api.get_me()
        households = api.get_households()
        tonies = api.get_all_creative_tonies()
    except Exception as e:
        fail(f"logged in, but reading the account failed: {e}\n"
             "The token works and the API objects do not match the library's "
             "expectations - the API has probably changed under it.")

    print(f"   ok, logged in as {me.email}")
    print(f"   {len(households)} household(s): "
          + ", ".join(h.name for h in households))
    print(f"   {len(tonies)} creative tonie(s):")
    for t in tonies:
        print(f"     - {t.name}  ({t.chaptersPresent} chapters, "
              f"{t.secondsPresent / 60:.0f} min)  id: {t.id}")


def diagnose() -> int:
    """The two checks, assuming credentials are already loaded. The CLI's
    `login` verb calls this directly (env is loaded by the time it runs)."""
    user, pwd = credentials()
    check_endpoint(user, pwd)
    check_library(user, pwd)
    print("\nLogin works. Next: `ponie list` for the full picture, "
          "chapter by chapter.")
    return 0


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None,
                    help="config+data directory (default: XDG; or set TONIE_HOME)")
    args = ap.parse_args()
    paths.configure(args.data_dir)
    load_dotenv(paths.ENV)
    return diagnose()


if __name__ == "__main__":
    sys.exit(main())

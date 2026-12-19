#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Patch generated engine branding and update URLs for this fork.

Runs automatically via npm `postimport` right after `surfer import` because:
  1. `@zen-browser/surfer`'s `branding-patch.ts` writes hardcoded
     `https://zen-browser.app/download/` prefs into
     `engine/browser/branding/<brand>/pref/firefox-branding.js`.
  2. Firefox's `pref_ReadDefaultPrefs` loads `defaults/preferences/*.js` in
     reverse alphabetical order, so `firefox-branding.js` (ASCII '-') loads
     AFTER `firefox.js` / `zen.js` (ASCII '.') and overwrites
     `prefs/zen/updates.yaml`!
  3. Firefox 162's `moz.configure` does not expose `MOZ_APPUPDATE_HOST` as a
     configure option, so `CONFIG["MOZ_APPUPDATE_HOST"]` is empty inside
     `build/moz.build` even when exported in `mozconfig`.
"""

import glob
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SURFER_JSON = os.path.join(ROOT, "surfer.json")
ENGINE_DIR = os.path.join(ROOT, "engine")


def load_fork_config():
    with open(SURFER_JSON, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    update_hostname = (cfg.get("updateHostname") or "").strip().strip("/")
    if not update_hostname:
        sys.exit("surfer.json is missing updateHostname")

    brands = cfg.get("brands") or {}
    brand_repos = {}
    for brand_name, brand_cfg in brands.items():
        repo = (((brand_cfg or {}).get("release") or {}).get("github") or {}).get("repo", "").strip()
        if repo:
            brand_repos[brand_name] = repo

    default_repo = brand_repos.get("release") or next(iter(brand_repos.values()), "")
    if not default_repo:
        sys.exit("surfer.json is missing brands.<brand>.release.github.repo")

    return update_hostname, brand_repos, default_repo


def set_pref(text, pref_name, pref_value):
    pattern = re.compile(
        rf'pref\(\s*"{re.escape(pref_name)}"\s*,\s*"[^"]*"\s*(?:,\s*(?:locked|sticky)\s*)?\)\s*;'
    )
    replacement = f'pref("{pref_name}", "{pref_value}");'
    new_text, count = pattern.subn(replacement, text)
    if count == 0:
        if new_text and not new_text.endswith("\n"):
            new_text += "\n"
        new_text += replacement + "\n"
    return new_text


def patch_branding_prefs(brand_repos, default_repo):
    branding_glob = os.path.join(ENGINE_DIR, "browser", "branding", "*", "pref", "firefox-branding.js")
    paths = sorted(glob.glob(branding_glob))
    if not paths:
        print("No generated firefox-branding.js files found under engine/browser/branding; skipping.")
        return

    for path in paths:
        brand_name = os.path.basename(os.path.dirname(os.path.dirname(path)))
        repo = brand_repos.get(brand_name, default_repo)
        releases_url = f"https://github.com/{repo}/releases"
        desired_prefs = {
            "app.update.url.manual": f"{releases_url}/latest",
            "app.update.url.details": releases_url,
            "app.releaseNotesURL": releases_url,
            "app.releaseNotesURL.aboutDialog": f"{releases_url}/tag/%VERSION%",
            "app.releaseNotesURL.prompt": f"{releases_url}/tag/%VERSION%",
        }

        with open(path, "r", encoding="utf-8") as f:
            original = f.read()

        updated = original
        for name, value in desired_prefs.items():
            updated = set_pref(updated, name, value)

        # Sanity check: ensure no official zen-browser.app URL survived in update/release-notes prefs
        for line in updated.splitlines():
            stripped = line.strip()
            if stripped.startswith(('pref("app.update.', 'pref("app.releaseNotesURL')) and "zen-browser.app" in stripped:
                sys.exit(f"Refusing to continue: official update URL remained in {path}: {stripped}")

        if updated != original:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(updated)
            print(f"Patched fork update/download URLs in {os.path.relpath(path, ROOT)} -> {repo}")
        else:
            print(f"Verified fork update/download URLs in {os.path.relpath(path, ROOT)} -> {repo}")


def patch_application_ini_in(update_hostname):
    app_ini_in = os.path.join(ENGINE_DIR, "build", "application.ini.in")
    if not os.path.isfile(app_ini_in):
        print("engine/build/application.ini.in not found; skipping.")
        return

    expected_line = f"URL=https://{update_hostname}/updates/browser/%BUILD_TARGET%/%CHANNEL%/update.xml"
    with open(app_ini_in, "r", encoding="utf-8") as f:
        original = f.read()

    updated, count = re.subn(r"^URL=.*$", expected_line, original, flags=re.MULTILINE)
    if count == 0:
        sys.exit(f"Could not find [AppUpdate] URL= line in {app_ini_in}")

    if "updates.zen-browser.app" in updated or "@MOZ_APPUPDATE_HOST@" in updated:
        sys.exit(f"Refusing to continue: unresolved/upstream update host remained in {app_ini_in}")

    if updated != original:
        with open(app_ini_in, "w", encoding="utf-8", newline="\n") as f:
            f.write(updated)
        print(f"Patched [AppUpdate] URL in {os.path.relpath(app_ini_in, ROOT)} -> {update_hostname}")
    else:
        print(f"Verified [AppUpdate] URL in {os.path.relpath(app_ini_in, ROOT)} -> {update_hostname}")


def patch_moz_build_fallback(update_hostname):
    moz_build = os.path.join(ENGINE_DIR, "build", "moz.build")
    if not os.path.isfile(moz_build):
        return

    with open(moz_build, "r", encoding="utf-8") as f:
        original = f.read()

    updated = re.sub(
        r'appini_defines\["MOZ_APPUPDATE_HOST"\]\s*=\s*"[^"]+"',
        f'appini_defines["MOZ_APPUPDATE_HOST"] = "{update_hostname}"',
        original,
    )
    if updated != original:
        with open(moz_build, "w", encoding="utf-8", newline="\n") as f:
            f.write(updated)
        print(f"Patched MOZ_APPUPDATE_HOST fallback in {os.path.relpath(moz_build, ROOT)} -> {update_hostname}")


def main():
    update_hostname, brand_repos, default_repo = load_fork_config()
    if not os.path.isdir(ENGINE_DIR):
        print("engine/ directory not present; skipping fork branding/update URL patch.")
        return
    patch_branding_prefs(brand_repos, default_repo)
    patch_application_ini_in(update_hostname)
    patch_moz_build_fallback(update_hostname)


if __name__ == "__main__":
    main()

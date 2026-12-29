#!/usr/bin/env -S uv run --project ../.. python
"""Sets up the Retroid Pocket 6 over adb, as root (userdebug's `adb root`): apps, emulators,
drivers, configs, Android settings. See README.md."""

import argparse
import concurrent.futures
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath

import yaml

ROOT = Path(__file__).resolve().parent
RECIPE = ROOT / "recipe.parmentier.yml"
MIRROR, BUILD, DOWNLOADS = ROOT / ".mirror", ROOT / ".build", ROOT / ".cache" / "downloads"
PARM = os.environ.get("PARM", "parm")
ADB = ["adb", *(("-s", os.environ["RP6"]) if "RP6" in os.environ else ())]  # RP6=<serial>, else the only device
# Each tree target's .parmentier folder (manifest, merge bases) stays on the device, so that a
# wiped device starts from scratch. Root-only: it holds copies of the configs, keys included.
STATE = "/data/local/rp6"
TMP = "/data/local/tmp/rp6"
OBTAINIUM = "dev.imranr.obtainium"
OBTAINIUM_APPS = f"/sdcard/Android/data/{OBTAINIUM}/files/app_data"
ESDE = "org.es_de.frontend"
HOME_INTENT = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME")
EXT_GIDS = {"data": 1078, "obb": 1079}  # ext_data_rw, ext_obb_rw

q = shlex.quote


def log(message: str) -> None:
    print(f"[rp6] {message}", flush=True)


def download(url: str, target: Path) -> Path:
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        headers = {"User-Agent": "Mozilla/5.0 (Linux; Android 17) rp6-install"}
        request = urllib.request.Request(url, headers=headers)
        if url.startswith("https://api.github.com/"):
            request.add_header("Accept", "application/octet-stream")  # a release asset, as Obtainium resolves them
            if token := os.environ.get("GITHUB_TOKEN"):  # mise's, from gh: 60 requests an hour without
                request.add_unredirected_header("Authorization", f"Bearer {token}")  # not to the file's host
        partial = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(request) as source, partial.open("wb") as f:
            shutil.copyfileobj(source, f)
        partial.rename(target)
    return target


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# adb


def adb(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run([*ADB, *args], input=data, stdout=subprocess.PIPE, check=True).stdout


def shell(*args: str, check: bool = True) -> str:
    return subprocess.run([*ADB, "shell", *args], stdout=subprocess.PIPE, text=True, check=check).stdout.strip()


def put(data: bytes, path: str) -> None:
    # Through `shell`, which returns once cat has written it all: `exec-in` returned before at
    # times, and what ran next read a file cut short.
    adb("shell", f"mkdir -p {TMP} && cat > {q(path)}", data=data)


def sh(script: str, check: bool = True) -> str:
    """Runs a script with the device's sh, pushed as a file: nothing needs quoting twice."""
    put(script.encode(), f"{TMP}/script.sh")
    return shell("sh", f"{TMP}/script.sh", check=check)


def untar(script: str, into: Path) -> int:
    """Extracts into a folder the tar a device script writes (if it writes one): its file count."""
    into.mkdir(parents=True, exist_ok=True)
    count = 0
    with subprocess.Popen([*ADB, "exec-out", script], stdout=subprocess.PIPE) as process:
        if process.stdout.peek(1):
            with tarfile.open(fileobj=process.stdout, mode="r|") as tar:
                for member in tar:
                    tar.extract(member, into, filter="data")
                    count += member.isfile()
    return count


def become_root() -> None:
    adb("wait-for-device")
    assert shell("getprop", "ro.product.device") == "RP6", "not the RP6: set RP6=<serial>"
    adb("root")
    # The adbd that `adb root` restarts can still answer for a moment, as the old one.
    for _ in range(30):
        if subprocess.run([*ADB, "shell", "id", "-u"], capture_output=True, text=True, check=False).stdout.strip() == "0":
            return
        time.sleep(1)
    raise SystemExit("adb root refused: enable Developer options › Rooted debugging")


def installed(package: str) -> bool:
    return shell("pm", "path", package, check=False).startswith("package:")


def uid(package: str) -> int:
    return int(shell("stat", "-c", "%u", f"/data/data/{package}"))


def wake() -> None:
    """Screen on and unlocked: a Flutter app such as Obtainium does nothing while it's off."""
    shell("input", "keyevent", "KEYCODE_WAKEUP")
    shell("wm", "dismiss-keyguard")


# parmentier


@functools.cache
def recipe_text() -> str:
    text = RECIPE.read_text()
    if "\nsops:" not in text:
        return text
    return subprocess.run(["sops", "decrypt", str(RECIPE)], stdout=subprocess.PIPE, text=True, check=True).stdout


def parm(command: str, *args: str, card: Path | None = None) -> None:
    card_arg = [str(card)] if card else []
    command_line = [PARM, command, "-", *card_arg, "--base", str(ROOT), "--lock-as", RECIPE.name, "--no-snippet", *args]
    subprocess.run(command_line, input=recipe_text(), text=True, check=True)


def build(target: str) -> Path:
    out = BUILD / target
    shutil.rmtree(out, ignore_errors=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    parm("build", "-o", str(out), "--target", target)
    return out


def tree(folder: Path) -> dict[str, tuple[int, int]]:
    """A local tree's files, as device paths: (size, mtime)."""
    return {
        "/" + p.relative_to(folder).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in folder.rglob("*")
        if p.is_file() and p.relative_to(folder).parts[0] != ".parmentier"
    }


class Place:
    """A tree path, the device's own. /data/data/<package>/… is an app's private data.
    /sdcard/Android/{data,obb}/<package>/… belongs to its app too: written below FUSE
    (/data/media/0) and given back to it, or it reads a root-owned file as EACCES. Other shared
    files go through FUSE, which owns them for apps."""

    def __init__(self, path: str):
        parts = PurePosixPath(path).parts
        self.package = None
        if parts[1:3] == ("data", "data") and len(parts) > 3:
            self.kind, self.package, self.prefix, self.base = "private", parts[3], "/data/data", "/data/data"
            self.home = f"/data/data/{self.package}"
        elif parts[1:3] == ("sdcard", "Android") and len(parts) > 4 and parts[3] in EXT_GIDS:
            self.kind, self.package, self.prefix, self.base = parts[3], parts[4], "/sdcard", "/data/media/0"
            self.home = f"/data/media/0/Android/{self.kind}/{self.package}"
        else:
            assert parts[1] == "sdcard", f"{path}: a tree path starts with /data/data/<package>/ or /sdcard/"
            self.kind, self.prefix, self.base = "shared", "/sdcard", "/storage/emulated/0"
        self.rel = str(PurePosixPath(path).relative_to(self.prefix))
        self.device = f"{self.base}/{self.rel}"
        self.local = f"{self.prefix[1:]}/{self.rel}"  # in a mirror


def pull(paths: list[str], into: Path) -> None:
    """The files among these device paths (or folders) that the device has, into a local folder."""
    groups: dict[tuple[str, str], list[str]] = {}
    for place in map(Place, paths):
        groups.setdefault((place.base, place.prefix), []).append(place.rel)
    for (base, prefix), rels in groups.items():
        put(("\n".join(rels) + "\n").encode(), f"{TMP}/pull.list")
        have = sh(f'cd {q(base)} 2>/dev/null || exit 0\nwhile IFS= read -r f; do [ -e "$f" ] && echo "$f"; done < {TMP}/pull.list\ntrue')
        if have:
            put((have + "\n").encode(), f"{TMP}/pull.list")
            local = into / prefix[1:]
            untar(f"tar -cf - -C {q(base)} -T {TMP}/pull.list", local)
            # A file left out would read as removed from the device.
            assert all((local / f).exists() for f in have.splitlines()), f"pull from {base} cut short: run it again"


def push(files: dict[str, Path], stop: tuple[str, ...] = ()) -> None:
    """Writes device path -> local file, the apps owning them (and `stop`) stopped meanwhile, then
    gives each app its files back."""
    places = [(Place(path), local) for path, local in files.items()]
    owners = sorted({(p.kind, p.package, p.home) for p, _ in places if p.package})
    packages = " ".join(sorted({package for _, package, _ in owners} | set(stop)))
    lines = ["set -e"]
    if packages:
        # Suspended, not only stopped: Android restarts the Home app (ES-DE) at once. Suspending it
        # drops it as Home, set back after.
        lines += [
            f"home=$(cmd package resolve-activity --brief {' '.join(HOME_INTENT)} | tail -n 1)",
            f"trap 'pm unsuspend {packages} >/dev/null; case $home in android/*) ;; */*) cmd package set-home-activity $home >/dev/null ;; esac' EXIT",
            f"pm suspend {packages} >/dev/null",
            f"for package in {packages}; do am force-stop $package; done",
        ]
    bases: dict[str, list[tuple[Place, Path]]] = {}
    for place, local in places:
        bases.setdefault(place.base, []).append((place, local))
    for index, (base, group) in enumerate(sorted(bases.items())):
        archive = BUILD / f"push-{index}.tar"
        archive.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "w", format=tarfile.PAX_FORMAT) as tar:
            for place, local in group:
                info = tar.gettarinfo(local, arcname=place.rel)
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                with local.open("rb") as f:
                    tar.addfile(info, f)
        adb("push", "-q", str(archive), f"{TMP}/push-{index}.tar")
        lines.append(f"mkdir -p {q(base)} && tar -xof {TMP}/push-{index}.tar -C {q(base)}")
    for kind, package, home in owners:
        app = uid(package)
        group, folder_mode = (app, "0771") if kind == "private" else (EXT_GIDS[kind], "2770")
        # Only what tar made (root's): the app's own files, and its cache folders' group, stay. Its
        # label holds its MLS categories, which restorecon leaves out: copied from its home.
        label = home if kind == "private" else f"/data/media/0/Android/{kind}"
        lines += [
            f"mkdir -p {q(home)}",
            (f"find {q(home)} -user 0 \\( -type d -exec chmod {folder_mode} {{}} + -o -type f -exec chmod 0660 {{}} + \\)"
             f" -exec chown -h {app}:{group} {{}} +"),
            f'chcon -R "$(stat -c %C {q(label)})" {q(home)}',
        ]
    sh("\n".join(lines))


def remove(paths: list[str], folders: list[str]) -> None:
    lines = [f"rm -f {q(Place(path).device)}" for path in paths]
    for folder in folders:
        try:
            lines.append(f"rmdir {q(Place(folder).device)} 2>/dev/null || true")
        except (AssertionError, IndexError):
            pass  # above any tree path: /data, /sdcard
    sh("\n".join(lines))


def load_mirror(target: str) -> tuple[Path, list[str]]:
    """A fresh mirror holding the target's parmentier state from the device: (mirror, its files)."""
    mirror = MIRROR / target
    shutil.rmtree(mirror, ignore_errors=True)
    untar(f"cd {STATE}/{target} 2>/dev/null && [ -d .parmentier ] && tar -cf - .parmentier; true", mirror)
    manifest = mirror / ".parmentier" / "manifest.json"
    return mirror, list(json.loads(manifest.read_text())["files"]) if manifest.exists() else []


def sync_tree(target: str, *parm_args: str, dry_run: bool = False) -> None:
    """parm sync over a mirror of the device's files, then what changed back to the device."""
    mirror, known = load_mirror(target)
    wanted = list(tree(build(target)))
    missing = sorted({p.package for p in map(Place, wanted) if p.package and not installed(p.package)})
    # A file not pushed would read as removed on the device at the next sync.
    assert not missing, f"{target}: install these first: {', '.join(missing)}"
    pull(sorted({*known, *wanted}), mirror)
    folders = {p for p in mirror.rglob("*") if p.is_dir()}
    before = tree(mirror)
    parm("sync", "--target", target, *(["--dry-run"] if dry_run else []), *parm_args, card=mirror)
    if dry_run:
        return
    after = tree(mirror)
    if changed := [path for path, stat in after.items() if before.get(path) != stat]:
        log(f"{target}: writing {len(changed)} file(s)")
        push({path: mirror / path[1:] for path in changed})
    if removed := [path for path in before if path not in after]:
        log(f"{target}: removing {len(removed)} file(s)")
        gone = sorted((d for d in folders if not d.exists()), key=lambda d: -len(d.parts))
        remove(removed, ["/" + d.relative_to(mirror).as_posix() for d in gone])
    # The state last, as parmentier writes it on a card last: a sync cut short is seen again.
    archive = BUILD / f"{target}.state.tar"
    with tarfile.open(archive, "w") as tar:
        tar.add(mirror / ".parmentier", arcname=".parmentier")
    adb("push", "-q", str(archive), f"{TMP}/state.tar")
    state = f"{STATE}/{target}"
    sh(f"mkdir -p {state} && chmod 700 {STATE} {state} && rm -rf {state}/.parmentier && tar -xof {TMP}/state.tar -C {state}")


def adopt(target: str, paths: list[str]) -> None:
    """Prints a package placing the device's files at PATH… (folders: every file in them)."""
    mirror, _ = load_mirror(target)
    pull(paths, mirror)
    parm("adopt", "--target", target, *paths, card=mirror)


# Logins
#
# The recipe's logins (its x-secrets, never placed) go into their apps' configs on the device, after
# a sync: those apps rewrite these files whole (ES-DE and RetroArch sorted), which no recipe change
# can merge into. RetroAchievements: Dolphin, PPSSPP and Flycast keep no password, only the token a
# login gives (the account's own until its password changes).
ES_SETTINGS = "/sdcard/ES-DE/settings/es_settings.xml"
RETROARCH_CFG = "/sdcard/Android/data/com.retroarch.aarch64/files/retroarch.cfg"
DOLPHIN_RA = "/sdcard/Android/data/org.dolphinemu.dolphinemu/files/Config/RetroAchievements.ini"
PPSSPP_SYSTEM = "/sdcard/Android/data/org.ppsspp.ppsspp/files/PSP/SYSTEM"
FLYCAST_CFG = "/sdcard/Android/data/com.flycast.emulator/files/emu.cfg"


def recipe_secret(name: str) -> dict:
    """A login of the recipe's x-secrets: a mapping, or its YAML text."""
    value = (yaml.safe_load(recipe_text()).get("x-secrets") or {}).get(name) or {}
    return (yaml.safe_load(value) or {}) if isinstance(value, str) else value


@functools.cache
def ra_token(username: str, password: str) -> str:
    """RetroAchievements' token for the login; stops with its reason when it refuses it."""
    body = urllib.parse.urlencode({"r": "login2", "u": username, "p": password}).encode()
    # Its server refuses a browser's User-Agent from a script.
    request = urllib.request.Request("https://retroachievements.org/dorequest.php", body, {"User-Agent": "rp6-install/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["Token"]
    except urllib.error.HTTPError as error:
        text = error.read().decode(errors="replace")
        try:
            reason = json.loads(text).get("Error") or text
        except json.JSONDecodeError:
            reason = text.strip()[:200] or error.reason
        # Its username, not the e-mail: an e-mail is no account to it (401).
        raise SystemExit(f"RetroAchievements refuses the recipe's login (HTTP {error.code}): {reason}") from None


def set_ini(text: str, values: dict[str, str], section: str | None = None) -> str:
    """An INI file with each key = value: its line replaced, else added (to [section]'s end)."""
    lines = text.splitlines()
    start, end = 0, len(lines)
    if section:
        head = next((i for i, line in enumerate(lines) if line.strip().lower() == f"[{section.lower()}]"), None)
        if head is None:
            lines += ["", f"[{section}]"]
            head = len(lines) - 1
        start = head + 1
        end = next((i for i in range(start, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    for key, value in values.items():
        found = next((i for i in range(start, end) if re.match(rf"\s*{re.escape(key)}\s*=", lines[i])), None)
        if found is None:
            while end > start and not lines[end - 1].strip():
                end -= 1
            lines.insert(end, "")
            found, end = end, end + 1
        lines[found] = f"{key} = {value}"
    return "\n".join(lines) + "\n"


def set_es_settings(text: str, values: dict[str, tuple[str, str]]) -> str:
    """ES-DE's es_settings.xml (a line per setting) with each name = (type, value)."""
    lines = [line for line in text.splitlines() if not any(f'name="{name}"' in line for name in values)]
    for name, (kind, value) in values.items():
        value = value.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
        lines.append(f'<{kind} name="{name}" value="{value}" />')
    return "\n".join(lines) + "\n"


def logins() -> None:
    """The recipe's logins in their apps' configs, those whose username isn't CHANGE-ME."""
    scraper, cheevos = recipe_secret("screenscraper"), recipe_secret("retroachievements")
    edits = {}  # device file -> its new text, from its text
    if scraper.get("username") not in (None, "", "CHANGE-ME"):
        values = {
            "ScraperUseAccountScreenScraper": ("bool", "true"),
            "ScraperUsernameScreenScraper": ("string", str(scraper["username"])),
            "ScraperPasswordScreenScraper": ("string", str(scraper["password"])),
        }
        edits[ES_SETTINGS] = lambda text: set_es_settings(text, values)
    user = str(cheevos.get("username") or "")
    if user not in ("", "CHANGE-ME"):
        token = ra_token(user, str(cheevos["password"]))
        retroarch = {"cheevos_enable": '"true"', "cheevos_username": json.dumps(user), "cheevos_token": json.dumps(token)}
        edits |= {
            RETROARCH_CFG: lambda text: set_ini(text, retroarch | {"cheevos_password": '""'}),
            DOLPHIN_RA: lambda text: set_ini(text, {"Enabled": "True", "Username": user, "ApiToken": token}, "Achievements"),
            f"{PPSSPP_SYSTEM}/ppsspp.ini": lambda text: set_ini(
                text, {"AchievementsEnable": "True", "AchievementsUserName": user}, "Achievements"
            ),
            f"{PPSSPP_SYSTEM}/ppsspp_retroachievements.dat": lambda _: token,
            FLYCAST_CFG: lambda text: set_ini(text, {"Enabled": "yes", "UserName": user, "Token": token}, "achievements"),
        }
    edits = {path: edit for path, edit in edits.items() if not Place(path).package or installed(Place(path).package)}
    staging = BUILD / "logins"
    shutil.rmtree(staging, ignore_errors=True)
    pull(list(edits), staging)
    changed = {}
    for path, edit in edits.items():
        local = staging / Place(path).local
        text = local.read_text() if local.exists() else ""
        if (new := edit(text)) != text:
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_text(new)
            changed[path] = local
    if changed:
        log(f"logins: {len(changed)} file(s)")
        push(changed, stop=(ESDE,))  # ES-DE would write its settings back
        shell("am", "start", *HOME_INTENT)
    shutil.rmtree(staging, ignore_errors=True)  # holds the logins


# Checks
#
# What can be checked without the device, before it's touched: what would stop the install stops
# it now, the rest (a token missing, say) is said and the install goes on.


def fetch(url: str, headers: dict | None = None) -> tuple[int, bytes]:
    """GET: the status and body, 0 and why when unreachable. GitHub's API with mise's GITHUB_TOKEN."""
    headers = {"User-Agent": "Mozilla/5.0 (Linux; Android 17) rp6-install", **(headers or {})}
    if url.startswith("https://api.github.com/") and "Authorization" not in headers and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError) as error:
        return 0, str(error).encode()


def check_source(app: dict) -> tuple[str | None, str | None]:
    """An Obtainium app's source: (a problem, a warning). A forge's newest release has a file its filter
    takes (only said: Obtainium may look further back); another page answers."""
    settings = json.loads(app.get("additionalSettings") or "{}")
    url, name = app["url"], app["id"]
    parts = urllib.parse.urlparse(url)
    path = parts.path.strip("/")
    if parts.hostname == "github.com":  # pre-releases left out, as Obtainium does unless told otherwise
        which = "?per_page=1" if settings.get("includePrereleases") else "/latest"
        api, assets = f"https://api.github.com/repos/{path}/releases{which}", lambda r: [a["name"] for a in r["assets"]]
    elif parts.hostname == "gitlab.com":
        project = urllib.parse.quote(path, safe="")
        api, assets = f"https://gitlab.com/api/v4/projects/{project}/releases?per_page=1", lambda r: [a["name"] for a in r["assets"]["links"]]
    else:
        headers = dict(h["requestHeader"].split(": ", 1) for h in settings.get("requestHeader", []))
        status, body = fetch(url, headers)
        return (None, None) if status == 200 else (f"{name}: {url} answers {status or body.decode()}", None)
    status, body = fetch(api)
    releases = json.loads(body) if status == 200 else None
    releases = [releases] if isinstance(releases, dict) else releases  # /latest: the release itself
    if not releases:
        return f"{name}: {url} has {'no release' if status == 200 else f'no answer ({status or body.decode()})'}", None
    pattern = settings.get("apkFilterRegEx")
    if pattern and not any(re.search(pattern, asset) for asset in assets(releases[0])):
        return None, f"{name}: no file of {url}'s newest release matches {pattern}"
    return None, None


def preflight(data: dict) -> None:
    problems: list[str] = []
    for tool in ("adb", PARM, "sops"):
        if not shutil.which(tool):
            problems.append(f"{tool} isn't on PATH: run from the repo, in mise's environment")
    key = os.environ.get("SOPS_AGE_KEY_FILE")
    if "\nsops:" in RECIPE.read_text() and not (key and Path(key).is_file() and Path(key).stat().st_size):
        problems.append(f"no age key in SOPS_AGE_KEY_FILE ({key}): the recipe can't be read")
    if problems:
        raise SystemExit("\n".join(problems))
    recipe = yaml.safe_load(recipe_text())
    problems += [f"recipe: no {target} target" for target in ("apks", "obtainium", "device") if target not in recipe.get("targets", {})]

    settings = data.get("settings") or {}
    problems += [f"settings.yml: no settings.{key}" for key in ("home", "games", "permissions") if key not in settings]
    if not re.match(r"/storage/[0-9A-F]{4}-[0-9A-F]{4}/", str(settings.get("games", ""))):
        problems.append("settings.yml: games is /storage/XXXX-XXXX/<folder>, on the microSD by its ID (`adb shell ls /storage`)")
    if not re.fullmatch(r"[\w.]+/[\w.$]+", str(settings.get("home", ""))):
        problems.append("settings.yml: home is <package>/<activity>")
    for package, permissions in (settings.get("permissions") or {}).items():
        if not isinstance(permissions, list) or not all(isinstance(p, str) for p in permissions):
            problems.append(f"settings.yml: permissions' {package} isn't a list of permissions")

    for path in sorted((ROOT / "files").rglob("*")):
        try:
            if path.suffix == ".xml":  # as a fragment: ES-DE's have several roots
                ET.fromstring(f"<_>{re.sub(r'^\s*<\?xml[^>]*\?>', '', path.read_text())}</_>")
            elif path.suffix == ".json":
                json.loads(path.read_text())
        except (ET.ParseError, json.JSONDecodeError) as error:
            problems.append(f"{path.relative_to(ROOT)}: {error}")
    apps = []
    for path in sorted((ROOT / "files" / OBTAINIUM_APPS[1:]).glob("*.json")):
        try:
            app = json.loads(path.read_text())
            if app.get("id") != path.stem or not app.get("url"):
                problems.append(f"{path.name}: its id isn't its name, or it has no url")
                continue
            for key, value in json.loads(app.get("additionalSettings") or "{}").items():
                if key.lower().endswith("regex") and isinstance(value, str):
                    try:
                        re.compile(value)
                    except re.error as error:
                        problems.append(f"{path.name}: {key}: {error}")
            apps.append(app)
        except json.JSONDecodeError:
            pass  # said above
    if not os.environ.get("GITHUB_TOKEN"):
        log("no GITHUB_TOKEN (mise's, from gh): APK downloads from GitHub share this IP's 60 requests an hour")
    elif fetch("https://api.github.com/rate_limit")[0] == 401:  # before the sources, which would all fail on it
        raise SystemExit("not touching the RP6: GitHub refuses GITHUB_TOKEN: `gh auth login`, then `cd .` for mise to read it again")
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for problem, warning in pool.map(check_source, apps):
            if problem:
                problems.append(problem)
            if warning:
                log(warning)

    github = (recipe.get("x-secrets") or {}).get("github")
    if not github or github == "CHANGE-ME":
        log("no x-secrets' github in the recipe: Obtainium checks with this network's 60 requests an hour")
    elif fetch("https://api.github.com/rate_limit", {"Authorization": f"Bearer {github}"})[0] == 401:
        log("GitHub refuses the recipe's x-secrets' github (expired?): Obtainium checks without it")
    cheevos = recipe_secret("retroachievements")
    if str(cheevos.get("username") or "") not in ("", "CHANGE-ME"):
        try:
            ra_token(str(cheevos["username"]), str(cheevos["password"]))  # logins() reuses it
        except SystemExit as refusal:
            problems.append(str(refusal))

    if problems:
        raise SystemExit("not touching the RP6:\n- " + "\n- ".join(problems))
    log("checks: ok")


def card_present(data: dict) -> None:
    """The microSD of the settings' games folder, before anything is written."""
    card = "/".join(data["settings"]["games"].split("/")[:3])
    if shell("ls", "-d", card, check=False) != card:
        raise SystemExit(f"no {card} on the RP6: insert the microSD, or set its ID in settings.yml (`adb shell ls /storage`)")


# Apps
#
# Obtainium owns the apps: the recipe seeds its list (a JSON per app in OBTAINIUM_APPS), it
# resolves each app's APK, and the first install goes through adb with Obtainium as installer of
# record, which lets it update them silently afterwards.


def install_recipe_apks() -> None:
    """Obtainium and ES-DE: the recipe's `apks` target, each file named after its package."""
    for apk in sorted(build("apks").glob("*.apk")):
        paths = shell("pm", "path", apk.stem, check=False).splitlines()
        base = next((p.removeprefix("package:") for p in paths if p.endswith("/base.apk")), None)
        if not base or shell("sha256sum", base).split()[0] != sha256(apk):
            log(f"install {apk.stem}")
            adb("install", "-r", str(apk))


def obtainium_list() -> list[str]:
    """Obtainium's list: the ids of the recipe's app JSONs."""
    folder = ROOT / "files" / OBTAINIUM_APPS[1:]
    return sorted(json.loads(path.read_text())["id"] for path in folder.glob("*.json"))


def resolved(package: str) -> tuple[str, str, str] | None:
    """The APK Obtainium resolved for an app: (file name, URL, version), once it has."""
    text = shell("cat", f"{Place(OBTAINIUM_APPS).device}/{package}.json", check=False)
    app = json.loads(text) if text.startswith("{") else {}
    urls = json.loads(app.get("apkUrls") or "[]")
    if not urls or not urls[0][1].startswith("http"):
        return None
    name, url = urls[max(app.get("preferredApkIndex") or 0, 0)]
    return urllib.parse.unquote(name), url, app.get("latestVersion", "unknown")


OBTAINIUM_PREFS = f"/data/data/{OBTAINIUM}/shared_prefs/FlutterSharedPreferences.xml"


def obtainium_token() -> None:
    """The recipe's GitHub token (x-secrets' `github`) in Obtainium's settings (Settings › GitHub),
    before it checks its list: without one, GitHub allows 60 requests an hour, fewer than a check
    of every app takes."""
    token = (yaml.safe_load(recipe_text()).get("x-secrets") or {}).get("github")
    if not token or token == "CHANGE-ME":
        return
    staging = BUILD / "obtainium-token"
    shutil.rmtree(staging, ignore_errors=True)
    pull([OBTAINIUM_PREFS], staging)
    local = staging / Place(OBTAINIUM_PREFS).local
    prefs = ET.fromstring(local.read_text()) if local.exists() else ET.Element("map")
    entry = prefs.find("string[@name='flutter.github-creds']")
    if entry is None:
        entry = ET.SubElement(prefs, "string", name="flutter.github-creds")
    if entry.text != str(token):
        entry.text = str(token)
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(b"<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n" + ET.tostring(prefs))
        push({OBTAINIUM_PREFS: local})
        log("obtainium: GitHub token set")
    shutil.rmtree(staging, ignore_errors=True)  # holds the token


def install_obtainium_apps() -> None:
    missing = [package for package in obtainium_list() if not installed(package)]
    if not missing:
        return
    # Opening Obtainium registers its background check; its refresh link checks every app now.
    wake()
    shell("monkey", "-p", OBTAINIUM, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(3)
    for attempt in range(30):
        if attempt % 6 == 0:
            wake()
            shell("am", "start", "-a", "android.intent.action.VIEW", "-d", "obtainium://refresh", OBTAINIUM)
        time.sleep(10)
        apks = {package: resolved(package) for package in missing}
        if all(apks.values()):
            break
        log(f"waiting for Obtainium to resolve: {', '.join(p for p, apk in apks.items() if not apk)}")
    else:
        raise SystemExit("Obtainium did not resolve every app: is the RP6 online? Check their sources in it")
    for package, (name, url, version) in apks.items():
        log(f"install {package} {version}")
        adb("install", "-r", "-i", OBTAINIUM, "--update-ownership", str(download(url, DOWNLOADS / package / version / name)))


def install_cores(data: dict) -> None:
    """RetroArch's cores, first install: its Online Updater keeps them current afterwards. Nightly
    and unpinned: the buildbot keeps no stable Android cores, and their names never change."""
    retroarch = data["retroarch"]
    folder = f"/data/data/{retroarch['package']}/cores"
    present = shell("ls", folder, check=False).split()
    files = {}
    for core in retroarch["cores"]:
        name = f"{core}_libretro_android.so"
        if name not in present:
            log(f"core {core}")
            archive = download(f"{retroarch['cores_url']}/{name}.zip", DOWNLOADS / "cores" / time.strftime("%Y-%m-%d") / f"{name}.zip")
            library = archive.with_suffix("")
            library.write_bytes(zipfile.ZipFile(archive).read(name))
            files[f"{folder}/{name}"] = library
    if files:
        push(files)


# Settings and Home


AYN = "org.lineageos.settings.ayn"
AYN_PREFS = f"/data/user_de/0/{AYN}/shared_prefs/{AYN}_preferences.xml"
AYN_NODES = "/sys/class/moorechip-joystick/joystick"


def configure(data: dict) -> None:
    settings = data["settings"]
    for namespace in ("system", "secure", "global"):
        for key, value in settings.get(namespace, {}).items():
            shell("settings", "put", namespace, key, str(value))
    shell("cmd", "uimode", "night", "yes" if settings["night_mode"] else "no")
    ayn(settings["ayn"])
    # Uninstalled for user 0: a preinstalled app stays on the system partition, to install-existing.
    present = shell("pm", "list", "packages", "--user", "0").replace("package:", "").split()
    for package in sorted(set(data["removed"]) & set(present)):
        log(f"removing {package}")
        shell("pm", "uninstall", "--user", "0", package)
    grant(data)


def ayn(values: dict[str, str]) -> None:
    """AYN's settings: into its preferences, which it writes to the controller's driver at boot,
    and into the driver now."""
    text = shell(f"cat {AYN_PREFS} 2>/dev/null", check=False)  # none before its first change
    prefs = ET.fromstring(text) if "<map" in text else ET.Element("map")
    for key, value in values.items():
        node = f"{AYN_NODES}/{key.removeprefix('gamepad_')}"
        for name, content in ((key, value), (f"{key}:node", node)):
            entry = prefs.find(f"string[@name='{name}']")
            if entry is None:
                entry = ET.SubElement(prefs, "string", name=name)
            entry.text = content
        sh(f"echo {q(value)} > {node}")
    owner, folder = uid(AYN), f"/data/user_de/0/{AYN}"
    shell("am", "force-stop", AYN)
    put(b"<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n" + ET.tostring(prefs), f"{TMP}/ayn.xml")
    sh(f"mkdir -p {folder}/shared_prefs && mv {TMP}/ayn.xml {AYN_PREFS} && chmod 660 {AYN_PREFS}"
       f" && chown -R {owner}:{owner} {folder}/shared_prefs && restorecon -R {folder}")


APP_OPS = {"MANAGE_EXTERNAL_STORAGE", "REQUEST_INSTALL_PACKAGES"}


def grant(data: dict) -> None:
    """settings.yml's `permissions` (folders are folder_grants'); every other runtime permission an
    app asks for is revoked, and "user fixed" so that it can't ask again."""
    permissions = data["settings"]["permissions"]
    lines = []
    for package in sorted({*permissions, *obtainium_list(), OBTAINIUM}):
        if not installed(package):
            continue
        names = permissions.get(package, [])
        dump = shell("dumpsys", "package", package)
        runtime = dump.partition("runtime permissions:")[2]
        section = re.search(r"requested permissions:\n((?:[ \t]+[\w.]+(?:: restricted=true)?\n)*)", dump)
        requested = {line.split(":")[0].strip() for line in (section.group(1) if section else "").splitlines()}
        if unasked := [n for n in names if not n.endswith("/") and f"android.permission.{n}" not in requested]:
            log(f"{package} doesn't ask for {', '.join(unasked)}: settings.yml lists it for nothing")
        # name -> its flags, for each runtime permission the app asks for
        asked = dict(re.findall(r"^\s*([\w.]+): granted=\w+(?:, flags=\[(.*)\])?$", runtime, re.MULTILINE))
        allowed = set()
        for name in names:
            if name in APP_OPS:
                lines.append(f"appops set {package} {name} allow")
            elif not name.endswith("/"):
                allowed.add(full := f"android.permission.{name}")
                if "USER_FIXED" in asked.get(full, ""):  # denied by an earlier run
                    lines.append(f"pm clear-permission-flags {package} {full} user-fixed")
                lines.append(f"pm grant {package} {full}")
        for full, flags in asked.items():
            if full not in allowed and not re.search(r"USER_FIXED|SYSTEM_FIXED|POLICY_FIXED", flags):
                lines += [f"pm revoke {package} {full}", f"pm set-permission-flags {package} {full} user-fixed"]
    sh("\n".join(lines))


ESDE_DATA = "/storage/emulated/0/ES-DE"
ESDE_PREFS = f"/data/data/{ESDE}/files/datastore/settings.preferences_pb"


def tree_uri(path: str) -> str:
    """The storage provider's folder URI of a path: primary:… internally, <card UUID>:… on a card."""
    volume, _, rel = path.removeprefix("/storage/").partition("/")
    if volume == "emulated":
        volume, rel = "primary", rel.partition("/")[2]
    return "content://com.android.externalstorage.documents/tree/" + urllib.parse.quote(f"{volume}:{rel}", safe="")


def proto(number: int, data: bytes) -> bytes:
    """A length-delimited protobuf field."""
    size, length = bytearray(), len(data)
    while True:
        size.append(length & 0x7F | (0x80 if length > 0x7F else 0))
        length >>= 7
        if not length:
            return bytes([number << 3 | 2]) + size + data


def seed_esde(games: str) -> None:
    """ES-DE's Preferences DataStore as its first-run setup leaves it, with its data and games
    folders: so ES-DE skips that setup, which would also turn its touch overlay back on. Written
    when it doesn't name the games folder."""
    shell("mkdir", "-p", games)
    if games.encode() in adb("exec-out", f"cat {ESDE_PREFS} 2>/dev/null"):
        return
    log(f"ES-DE: games in {games}")
    values = {"appDataDirectoryUri": tree_uri(ESDE_DATA), "appDataDirectory": ESDE_DATA,
              "romDirectoryUri": tree_uri(games), "romDirectory": games}
    # A map of strings: entry 1 = key 1 + value 2, a value holding its string_value in 5.
    local = BUILD / "esde-prefs.pb"
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(b"".join(proto(1, proto(1, k.encode()) + proto(2, proto(5, v.encode()))) for k, v in values.items()))
    push({ESDE_PREFS: local})


GRANTS = "/data/system/urigrants.xml"


def folder_grants(data: dict) -> None:
    """Grants the emulators that ES-DE starts with a content:// link (its %ROMSAF%) their folders
    (permissions ending in /), as Android's folder picker would: without, they find no file there.
    Android keeps these grants in memory and writes them to GRANTS, so it's stopped while the file
    changes: the screen goes black for a few seconds."""
    games = data["settings"]["games"].rstrip("/")
    wanted = {
        (package, tree_uri(name.rstrip("/") if name.startswith("/") else f"{games}/{name.rstrip('/')}"))
        for package, names in data["settings"]["permissions"].items()
        if installed(package)
        for name in names
        if name.endswith("/")
    }
    # None yet on a new device, until a first grant.
    grants = ET.fromstring(shell(f"[ -e {GRANTS} ] && abx2xml {GRANTS} - || echo '<uri-grants />'"))
    missing = wanted - {(g.get("targetPkg"), g.get("uri")) for g in grants.iter("uri-grant")}
    if not missing:
        return
    for package, uri in sorted(missing):
        log(f"folder grant: {package} -> {urllib.parse.unquote(uri.rpartition('/')[2])}")
        ET.SubElement(grants, "uri-grant", {
            "sourceUserId": "0", "targetUserId": "0", "sourcePkg": "com.android.externalstorage", "targetPkg": package,
            "uri": uri, "prefix": "true", "modeFlags": "3", "createdTime": str(int(time.time() * 1000)),
        })
    put(ET.tostring(grants, xml_declaration=True, encoding="utf-8"), f"{TMP}/urigrants.xml")
    # Back once the user is unlocked: a Home set before then is dropped at the unlock.
    sh(f"""set -e
stop
xml2abx {TMP}/urigrants.xml {GRANTS}
chown system:system {GRANTS}
chmod 600 {GRANTS}
restorecon {GRANTS}
start
sleep 5
until am get-started-user-state 0 2>/dev/null | grep -q RUNNING_UNLOCKED; do sleep 1; done
input keyevent KEYCODE_WAKEUP
wm dismiss-keyguard
""")
    for _ in range(30):  # read once the package manager is up
        granted = shell("dumpsys", "activity", "permissions", check=False)
        if all(uri in granted for _, uri in missing):
            return
        time.sleep(1)
    raise SystemExit("Android dropped the folder grants")


def set_home(activity: str) -> None:
    package = activity.split("/")[0]
    shell("cmd", "role", "add-role-holder", "--user", "0", "android.app.role.HOME", package, "0")
    shell("cmd", "package", "set-home-activity", "--user", "0", activity)
    home = shell("cmd", "package", "resolve-activity", "--brief", *HOME_INTENT).splitlines()[-1]
    assert home.startswith(f"{package}/"), f"{package} isn't Home: {home}"
    shell("am", "start", *HOME_INTENT)  # the old Home stays on screen until then
    log(f"Home: {package}")


# Commands


def apps(data: dict) -> None:
    install_recipe_apks()
    grant(data)
    # Before Obtainium's first start, which would write preferences of its own where the recipe places them;
    # on a later run, stopped so that it reads them again.
    shell("am", "force-stop", OBTAINIUM)
    sync_tree("obtainium")
    obtainium_token()
    install_obtainium_apps()
    grant(data)


def settings(data: dict) -> None:
    configure(data)
    seed_esde(data["settings"]["games"].rstrip("/"))
    folder_grants(data)
    set_home(data["settings"]["home"])


def install(data: dict) -> None:
    apps(data)
    # Before any emulator's first start, which would write configs of its own where the recipe
    # places them (RetroArch then extracts its assets around the recipe's retroarch.cfg).
    install_cores(data)
    sync_tree("device")
    logins()
    settings(data)
    log("done: see README.md for what is left to do by hand")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("install", help="everything (default)")
    commands.add_parser("apps", help="Obtainium, ES-DE, Obtainium's list and its first installs")
    commands.add_parser("settings", help="Android settings, permissions, folder grants, ES-DE as Home")
    for name in ("diff", "sync"):
        command = commands.add_parser(name, help=f"{name} a tree (both if none), sync then the logins")
        command.add_argument("target", nargs="?", choices=("obtainium", "device"))
        command.add_argument("parm_args", nargs=argparse.REMAINDER, help="passed to parm sync")
    commands.add_parser("lock", help="add the recipe's GitHub sources parmentier.lock lacks (no device)")
    command = commands.add_parser("adopt", help="print a package placing the device's files")
    command.add_argument("target", choices=("obtainium", "device"))
    command.add_argument("paths", nargs="+", help="device paths, such as /sdcard/ES-DE/settings")
    args = parser.parse_args()
    data = yaml.safe_load((ROOT / "settings.yml").read_text())
    if args.command == "lock":
        parm("lock")
        return
    if args.command in (None, "install", "apps", "settings", "sync"):
        preflight(data)

    become_root()
    if args.command in (None, "install", "settings"):
        card_present(data)
    try:
        match args.command or "install":
            case "install":
                install(data)
            case "apps":
                apps(data)
            case "settings":
                settings(data)
            case "diff" | "sync":
                for target in [args.target] if args.target else ["obtainium", "device"]:
                    sync_tree(target, *args.parm_args, dry_run=args.command == "diff")
                if args.command == "sync" and args.target in (None, "device"):
                    logins()
            case "adopt":
                adopt(args.target, args.paths)
    finally:
        subprocess.run([*ADB, "unroot"], capture_output=True, check=False)


if __name__ == "__main__":
    main()

"""Write the public update feed (a checkout of iwuvu/merope-releases): latest.json with channels, bundles, installers.

Used by .github/workflows/release-merope.yml (publish) and promote-merope.yml (promote, withdraw, floor). Plain
Python 3, no packages. merope/updater.py reads what this writes.

latest.json
    {"version", "sha", "epoch", "bundle", "sha256"}      the STABLE build at the top level (copies before v1.6.2)
    "channels": {"stable": {...same 5 fields}, "beta": {...}}
    "withdrawn": ["v1.6.3", ...]                         never installed; copies running one are moved off it
    "min_version": "v1.6.2", "max_age_days": 14           optional floors: older copies are forced to update

Files: update/<version>/merope.tar.gz (one per version still named by a channel; others are pruned, every version
stays on the private repo's Releases), stable installers at the top, beta installers under beta/.

    python release_feed.py publish  --dir PUB --channel beta --version v1.6.2 --sha S --epoch E --bundle B.tar.gz
                                    [--installers a.zip b.exe ...] [--changelog CHANGELOG.md]
    python release_feed.py promote  --dir PUB --version v1.6.2       copy the beta build to stable
    python release_feed.py withdraw --dir PUB --version v1.6.2 [--undo]
    python release_feed.py floor    --dir PUB [--min-version v1.6.2] [--max-age-days 14]   ("" / 0 clears)

Never overwrite: publishing a version a channel already names, or that is withdrawn, fails; promote only copies the
build that beta names (same bytes, same sha256).
"""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

CHANNELS = ("stable", "beta")
INSTALLERS = ("Merope_Setup.exe", "Merope-Windows-x64.zip", "Merope-macOS.zip")


class FeedError(Exception):
    pass


def norm(v: str) -> str:
    return str(v or "").strip().lstrip("v").lower()


def load(pub: Path) -> dict:
    p = pub / "latest.json"
    if not p.exists():
        return {"channels": {}}
    feed = json.loads(p.read_text(encoding="utf-8"))
    chans = feed.get("channels") if isinstance(feed.get("channels"), dict) else {}
    if "stable" not in chans and feed.get("sha"):      # a pre-channel feed: its top level is the stable build
        chans["stable"] = {k: feed[k] for k in ("version", "sha", "epoch", "bundle", "sha256") if k in feed}
    feed["channels"] = chans
    return feed


def save(pub: Path, feed: dict):
    chans = feed.get("channels") or {}
    out = {}
    st = chans.get("stable")
    if st:                                       # old clients read only these
        out.update({k: st[k] for k in ("version", "sha", "epoch", "bundle", "sha256")})
    out["channels"] = {c: chans[c] for c in CHANNELS if chans.get(c)}
    for k in ("withdrawn", "min_version", "max_age_days"):
        if feed.get(k):
            out[k] = feed[k]
    (pub / "latest.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    prune(pub, out)
    return out


def prune(pub: Path, feed: dict):
    """Drop update bundles no channel names any more."""
    keep = {str(e.get("bundle", "")) for e in (feed.get("channels") or {}).values()}
    upd = pub / "update"
    if not upd.exists():
        return
    for f in list(upd.rglob("*")):
        if f.is_file() and f.relative_to(pub).as_posix() not in keep:
            f.unlink()
    for d in sorted((d for d in upd.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)):
        if not any(d.iterdir()):
            d.rmdir()


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def publish(pub: Path, channel: str, version: str, sha: str, epoch: int, bundle: Path, installers=()) -> dict:
    if channel not in CHANNELS:
        raise FeedError(f"channel must be one of {CHANNELS}")
    feed = load(pub)
    if norm(version) in {norm(w) for w in feed.get("withdrawn", [])}:
        raise FeedError(f"{version} is withdrawn: tag a new version")
    for c, e in feed["channels"].items():
        if norm(e.get("version")) == norm(version):
            raise FeedError(f"{version} is already published on {c}: old versions are never overwritten, tag a new one")
    rel = f"update/{version}/merope.tar.gz"
    (pub / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(bundle, pub / rel)
    feed["channels"][channel] = {"version": version, "sha": sha, "epoch": int(epoch), "bundle": rel,
                                 "sha256": sha256(pub / rel)}
    dest = pub if channel == "stable" else pub / "beta"
    dest.mkdir(parents=True, exist_ok=True)
    for f in installers:
        shutil.copyfile(f, dest / Path(f).name)
    return save(pub, feed)


def promote(pub: Path, version: str) -> dict:
    feed = load(pub)
    beta = feed["channels"].get("beta")
    if not beta or norm(beta.get("version")) != norm(version):
        raise FeedError(f"beta is {beta.get('version') if beta else 'empty'}, not {version}: only the build beta "
                        "names can be promoted")
    if norm(version) in {norm(w) for w in feed.get("withdrawn", [])}:
        raise FeedError(f"{version} is withdrawn")
    st = feed["channels"].get("stable")
    if st and norm(st.get("version")) == norm(version):
        raise FeedError(f"{version} is already stable")
    if st and int(st.get("epoch", 0)) > int(beta["epoch"]):
        raise FeedError(f"stable ({st.get('version')}) is newer than {version}")
    if sha256(pub / beta["bundle"]) != beta["sha256"]:
        raise FeedError("the beta bundle on the page does not match its sha256")
    feed["channels"]["stable"] = dict(beta)
    for name in INSTALLERS:
        if (pub / "beta" / name).exists():
            shutil.copyfile(pub / "beta" / name, pub / name)
    return save(pub, feed)


def withdraw(pub: Path, version: str, undo: bool = False) -> dict:
    feed = load(pub)
    w = [x for x in feed.get("withdrawn", []) if norm(x) != norm(version)]
    if not undo:
        w.append(version)
    feed["withdrawn"] = w
    return save(pub, feed)


def floor(pub: Path, min_version=None, max_age_days=None) -> dict:
    feed = load(pub)
    if min_version is not None:
        feed["min_version"] = min_version or None
    if max_age_days is not None:
        feed["max_age_days"] = int(max_age_days or 0) or None
    return save(pub, feed)


def readme(pub: Path, feed: dict, changelog: Path | None = None) -> str:
    chans = feed.get("channels") or {}
    st, be = chans.get("stable"), chans.get("beta")
    ver = st["version"] if st else (be["version"] if be else "")
    lines = [f"# Merope {ver}", "", "A voice companion for Windows and macOS.", "", "## Download",
             "- **Windows 10/11:** [Merope_Setup.exe](../../raw/main/Merope_Setup.exe), run it, then click **Install**.",
             "- **macOS 12+:** [Merope-macOS.zip](../../raw/main/Merope-macOS.zip), unzip, drag Merope.app to "
             "Applications, right-click › **Open** the first time.", "",
             "Already have Merope? She updates herself from this page. No account or key needed."]
    if be and (not st or be["version"] != st["version"]):
        lines += ["", f"Beta: {be['version']} (Settings › Updates › Update channel › Beta; installers in "
                  "[beta/](beta/))."]
    if changelog and changelog.exists() and ver:
        lines += ["", "## What's new"]
        on = False
        for ln in changelog.read_text(encoding="utf-8").splitlines():
            if ln.startswith(f"## {ver} "):
                on = True
                continue
            if on and ln.startswith("## "):
                break
            if on and ln.strip() != "---":
                lines.append(ln)
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--dir", required=True)
    p.add_argument("--channel", default="beta")
    p.add_argument("--version", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--epoch", required=True, type=int)
    p.add_argument("--bundle", required=True)
    p.add_argument("--installers", nargs="*", default=[])
    p.add_argument("--changelog")
    p = sub.add_parser("promote")
    p.add_argument("--dir", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--changelog")
    p = sub.add_parser("withdraw")
    p.add_argument("--dir", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--undo", action="store_true")
    p.add_argument("--changelog")
    p = sub.add_parser("floor")
    p.add_argument("--dir", required=True)
    p.add_argument("--min-version")
    p.add_argument("--max-age-days")
    p.add_argument("--changelog")
    a = ap.parse_args(argv)
    pub = Path(a.dir)
    try:
        if a.cmd == "publish":
            feed = publish(pub, a.channel, a.version, a.sha, a.epoch, Path(a.bundle), a.installers)
        elif a.cmd == "promote":
            feed = promote(pub, a.version)
        elif a.cmd == "withdraw":
            feed = withdraw(pub, a.version, a.undo)
        else:
            feed = floor(pub, a.min_version, a.max_age_days)
    except FeedError as e:
        print(f"::error::{e}")
        return 1
    ch = getattr(a, "changelog", None)
    (pub / "README.md").write_text(readme(pub, feed, Path(ch) if ch else None), encoding="utf-8")
    print(json.dumps(feed, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

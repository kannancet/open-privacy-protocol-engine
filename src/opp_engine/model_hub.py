"""OPP Model from Hugging Face: download once, verify, keep it in the user's cache.

OPP Model releases live on the Hugging Face Hub (`tiny-bubble-company/opp-model`), one tag per version.
`opp-engine generate` uses the model automatically: the first run downloads the runtime files of the
pinned version, checks them, and caches them; later runs work offline. `opp-engine model pull` does
the download ahead of time (for example in a container image).

  Files       model.onnx (int8), tokenizer.json, labels.json, metrics.json, checked against SHA256SUMS
  Cache       $OPP_MODEL_HOME, else $XDG_CACHE_HOME/opp-engine/models, else ~/.cache/opp-engine/models
  Version     PINNED below; OPP_MODEL_REVISION=<tag> (or --revision) picks another release
  Off         OPP_MODEL=off, or --no-opp-model

For the pinned release the expected digests are part of this package, so a changed file on the Hub is
refused. For any other revision the files are checked against that revision's own SHA256SUMS
(integrity, not authorship).

Pip cannot run code when a package is installed, so the model is fetched on first use rather than at
`pip install` time.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = "tiny-bubble-company/opp-model"
PINNED = "v1"
FILES = ("model.onnx", "tokenizer.json", "labels.json", "metrics.json")
# SHA-256 of the pinned release's files (from its SHA256SUMS on the Hub).
DIGESTS = {
    "v1": {
        "model.onnx": "5f43392e98663232fbd7acc1940d71d2e24380e2365287e126ff1743c41af554",
        "tokenizer.json": "9fd55248d51d33976b324fc11592e28071da7d41e0e9401dfb7082e30574b7b1",
        "labels.json": "b96c72dc905913b286c1c8ca1a25e94bfd35553b8aa6df39d889399395b8c33b",
        "metrics.json": "02389d2c331eb3ad031a798ff23d800f052ef3ede4b12f7819d1735d2984ce0d",
    },
}


def endpoint():
    return os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")


OFF = {"off", "0", "false", "no", "none"}


def home():
    if os.environ.get("OPP_MODEL_HOME"):
        return Path(os.environ["OPP_MODEL_HOME"]).expanduser()
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "opp-engine" / "models"


def revision(rev=None):
    return rev or os.environ.get("OPP_MODEL_REVISION") or PINNED


def folder(rev=None, repo=REPO):
    return home() / repo.replace("/", "--") / revision(rev)


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def installed(rev=None, repo=REPO):
    """The cached release folder if it is complete and verified, else None."""
    d = folder(rev, repo)
    ok = d / ".verified"
    if ok.exists() and all((d / f).exists() for f in FILES):
        return d
    return None


def _get(url, dest, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "opp-engine"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)


def _expected(rev, repo, tmp):
    if repo == REPO and rev in DIGESTS:
        return DIGESTS[rev]
    sums = tmp / "SHA256SUMS"
    _get(f"{endpoint()}/{repo}/resolve/{rev}/SHA256SUMS", sums)
    out = {}
    for line in sums.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[1].lstrip("*")] = parts[0].lower()
    return out


def pull(rev=None, repo=REPO, force=False, log="stderr"):
    """Download and verify a release into the cache; return its folder."""
    log = sys.stderr if log == "stderr" else log
    rev = revision(rev)
    d = folder(rev, repo)
    if not force and installed(rev, repo):
        return d
    d.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=d.parent) as t:
        tmp = Path(t)
        expected = _expected(rev, repo, tmp)
        missing = [f for f in FILES if f not in expected]
        if missing:
            raise RuntimeError(f"{repo}@{rev} has no checksum for {', '.join(missing)}")
        if log:
            print(f"downloading OPP Model {rev} from {endpoint()}/{repo} (about 40 MB, once) ...", file=log)
        for f in FILES:
            _get(f"{endpoint()}/{repo}/resolve/{rev}/{f}", tmp / f)
            got = _sha256(tmp / f)
            if got != expected[f]:
                raise RuntimeError(f"OPP Model {rev}: {f} does not match its checksum (got {got[:12]}...)")
        (tmp / ".verified").write_text(json.dumps({"repo": repo, "revision": rev, "files": {f: expected[f] for f in FILES}}))
        if d.exists():
            shutil.rmtree(d)
        os.replace(tmp, d)
        tmp.mkdir()  # TemporaryDirectory cleans up a path that must exist
    if log:
        print(f"OPP Model {rev} ready in {d}", file=log)
    return d


def resolve(option=None, auto=True, log="stderr"):
    """The model folder to use, or None for rules only.

    `option` is --opp-model: a folder, "auto"/"default" (the Hub release), or "off". Without it,
    OPP_MODEL is read the same way. When neither is set and `auto` is true, the pinned release is
    used, downloaded on first use; if it cannot be downloaded the engine says so and runs on rules.
    """
    log = sys.stderr if log == "stderr" else log
    choice = option or os.environ.get("OPP_MODEL")
    if choice and choice.lower() in OFF:
        return None
    if choice and choice.lower() not in ("auto", "default"):
        return Path(choice).expanduser()
    if not choice and not auto:
        return None
    have = installed()
    if have:
        return have
    try:
        return pull(log=log)
    except Exception as e:  # offline, proxy, Hub down: never stop a run for the optional model
        if log:
            print(f"OPP Model not available ({e}); continuing with the rule detectors. "
                  "Run `opp-engine model pull` when online, or set OPP_MODEL=off to silence this.", file=log)
        return None


def info(rev=None):
    d = installed(rev)
    out = {"repo": REPO, "revision": revision(rev), "pinned": PINNED, "cache": str(folder(rev)), "installed": bool(d)}
    if d:
        m = json.loads((d / "metrics.json").read_text())
        out["acceptance"] = {k: v.get("pass") for k, v in (m.get("acceptance") or {}).items() if isinstance(v, dict)}
    return out

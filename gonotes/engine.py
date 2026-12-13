"""Pinned KataGo installation and 19x19 GTP sessions for study runs."""

from contextlib import contextmanager
from hashlib import file_digest
from http.client import HTTPException
import os
from pathlib import Path
from shutil import copyfileobj
import subprocess
from threading import Lock
from tempfile import TemporaryDirectory
from typing import NamedTuple
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

RELEASE = ("https://github.com/lightvector/KataGo/releases/download/v1.16.4/"
           "katago-v1.16.4-eigenavx2-windows-x64.zip")
RELEASE_SHA256 = "99688300d10e9fda58c54bf8b8e62fa6cbb7b1e2d75ae90c22bd2a24aefaf670"
MODEL_BASE = "https://media.katagotraining.org/uploaded/networks/models/kata1/"

# Runtime files from the release archive.
RUNTIME = {
    "katago.exe": "bad55cf31ec42f58dec821a2e428c8d45d9e4697f9e2741b8aa644d03a37acfc",
    "libcrypto-3-x64.dll": "1f6560dc57d177417932d04295fcb5f5b9b3414bd3baa75897d8e8bb49e904b7",
    "libssl-3-x64.dll": "45434db8a17a9ddf3953d85de7e2e4d0c22866593c490e18128ee5c7931db6d1",
    "libz.dll": "f41b06ae70e84ce4215e657a9fed61b71b590423d0b19687dced8f95d759b319",
    "libzip.dll": "1c3151e9eab8bddffffd0cd180a5258b0de6cb8e780e47f7bd61b48875c1522f",
    "msvcp140.dll": "003da4807acdc912e67edba49be574daa5238bb7acff871d8666d16f8072ff89",
    "msvcp140_1.dll": "a61901a4d719a3e1cc4fa8f629218571330331e8dde2ef1f05c34845b180928e",
    "msvcp140_2.dll": "3d15cfe238ac1863bbe65501f05d561162f28032b80f2c8d9a1fc7b22f8445a2",
    "msvcp140_atomic_wait.dll": "0fcf613254644c2ea451a693d7737741b8041f11decb8feffd3b34e00220620a",
    "msvcp140_codecvt_ids.dll": "a714b498ab7b4b0508e69f66ca15196df605844d4d6d5e43969a5f1fd7d7e9e4",
    "vcruntime140.dll": "a8f950b4357ec12cfccddc9094cca56a3d5244b95e09ea6e9a746489f2d58736",
    "vcruntime140_1.dll": "e4b533a94e02c574780e4b333fcf0889f65ed00d39e32c0fbbda2116f185873f",
}


class _Network(NamedTuple):
    target: int | None
    elo: float
    error: float
    games: int
    filename: str
    size: int
    digest: str


# Nearest checkpoints to the 2,000-point targets in the KataGo Training
# ratings snapshot. Preserve the original Weak network for archived runs.
_NETWORKS = {
    "Very weak": _Network(
        0, 481.4, 16.3, 7879, "kata1-b6c96-s1248000-d550347.txt.gz", 5_074_165,
        "53213c59621497291dfad3415b44465ac82e302c3fd606381027581832be0f58",
    ),
    "Elo 2k": _Network(
        2000, 1931.5, 14.2, 4023, "kata1-b6c96-s8982784-d2082583.txt.gz", 4_995_550,
        "7b7d561835c2821c9ddfb1c8fd1688ba20e4a252f1dea15268b0361653ef7b59",
    ),
    "Elo 4k": _Network(
        4000, 3952.4, 15.7, 4020, "kata1-b6c96-s18429184-d3197121.txt.gz", 4_978_412,
        "fc59caa7083de7937cc515042e372e9ae90bb7f3954cafddee3eeac83e39ae99",
    ),
    "Medium": _Network(
        6000, 6007.4, 15.2, 4022, "kata1-b6c96-s29422336-d4533650.txt.gz", 4_974_162,
        "fcff2eb7537ca65538971d8232f6a4d35c007563a09308bcb550ce42729d4544",
    ),
    "Elo 8k": _Network(
        8000, 7967.6, 14.5, 4022, "kata1-b6c96-s46949632-d6822967.txt.gz", 4_975_898,
        "9af5ac70976ee7c4fa8801faaae554b189604a6bad372251629ddcb1592a5f14",
    ),
    "Strong": _Network(
        10000, 9971.0, 14.0, 4023, "kata1-b6c96-s175395328-d26788732.txt.gz", 4_967_720,
        "48d6754de3c4754f95bf6a5ca40957a49e5e915aaaeede133a17b9ccf8fa5fcb",
    ),
    "Elo 12k": _Network(
        12000, 11980.4, 13.5, 4030, "kata1-b20c256-s296783360-d161530882.txt.gz", 113_749_755,
        "00bd76d9c2c1680ccfed3dc9e152d692696a8ddd0c14112715921f013b282ac9",
    ),
    "Elo 14k": _Network(
        14000, 14000.2, 12.1, 4285, "kata1-b28c512nbt-s9375368960-d4907135673.bin.gz", 271_450_524,
        "da974490e5eb49b49162db3dba87f4243eeb17bc1f87c00cd7be59e868f5089d",
    ),
    "Weak": _Network(
        None, 1851.6, 13.9, 4026, "kata1-b6c96-s8080640-d1961030.txt.gz", 4_999_191,
        "bb7cac22fab47560a8778fd291069fbb2f42ea3323ad6a9f2a952cff44b81463",
    ),
}
TARGETS = {key: net.target for key, net in _NETWORKS.items() if net.target is not None}
RATINGS = {key: net.elo for key, net in _NETWORKS.items()}
UNCERTAINTY = {key: net.error for key, net in _NETWORKS.items()}
GAMES = {key: net.games for key, net in _NETWORKS.items()}
SIZES = {key: net.size for key, net in _NETWORKS.items()}
MODELS = {net.filename: net.digest for net in _NETWORKS.values()}
FILES = RUNTIME | MODELS

CONFIG = """rules = tromp-taylor
defaultBoardSize = 19
maxVisits = 16
numSearchThreads = 1
nnMaxBatchSize = 1
ponderingEnabled = false
allowResignation = false
resignThreshold = -0.90
resignConsecTurns = 3
logToStderr = false
logSearchInfo = false
logAllGTPCommunication = false
"""
SETTINGS = ",".join(line.replace(" ", "") for line in CONFIG.splitlines())


def _folder():
    local = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return Path(os.getenv("GONOTES_KATAGO_DIR") or local / "GoNotes" / "katago").resolve()


ENGINE = _folder()
KATAGO_NETWORKS = {key: ENGINE / net.filename for key, net in _NETWORKS.items()}


def is_cached(tier: str) -> bool:
    """Fast display hint only. Always verify the actual bytes before running."""
    try:
        return KATAGO_NETWORKS[tier].stat().st_size == SIZES[tier]
    except OSError:
        return False


def _required(tiers):
    if tiers is None:
        return FILES
    if isinstance(tiers, str):
        tiers = (tiers,)
    return (*RUNTIME, *dict.fromkeys(_NETWORKS[key].filename for key in tiers))


def _verified(path):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest() == FILES[path.name]


def installed(tiers=None) -> bool:
    """Verify the runtime and selected networks, or the complete installation."""
    try:
        return all(_verified(ENGINE / name) for name in _required(tiers))
    except OSError:
        return False


def _download(url, destination):
    request = Request(url, headers={"User-Agent": "GoNotes/1.2"})
    with urlopen(request, timeout=90) as response, destination.open("xb") as out:
        copyfileobj(response, out, length=1024 * 1024)


def install(tiers=None) -> None:
    """Stage and verify only missing files. Never replace an unexpected file."""
    try:
        ENGINE.mkdir(parents=True, exist_ok=True)
        missing = []
        for name in _required(tiers):
            path = ENGINE / name
            if not path.exists():
                missing.append(name)
            elif not _verified(path):
                raise RuntimeError(f"KataGo verification failed. Move {path} aside and retry.")
        if not missing:
            return
        with TemporaryDirectory(dir=ENGINE) as temp:
            stage = Path(temp)
            if any(name in RUNTIME for name in missing):
                bundle = stage / "runtime.zip"
                _download(RELEASE, bundle)
                with bundle.open("rb") as stream:
                    if file_digest(stream, "sha256").hexdigest() != RELEASE_SHA256:
                        raise RuntimeError("KataGo archive failed verification. Try again.")
                with ZipFile(bundle) as archive:
                    for name in missing:
                        if name in RUNTIME:
                            (stage / name).write_bytes(archive.read(name))
            for name in missing:
                if name in MODELS:
                    _download(MODEL_BASE + name, stage / name)
                if not _verified(stage / name):
                    raise RuntimeError(f"KataGo verification failed for {name}. Try again.")
            for name in missing:
                (stage / name).rename(ENGINE / name)
    except (OSError, HTTPException, BadZipFile) as exc:
        raise RuntimeError("Could not install KataGo. Check your connection and disk space.") from exc


_sessions = set()
_lock = Lock()


def shutdown():
    """Stop all player and referee processes on application exit."""
    with _lock:
        for child in _sessions:
            if child.poll() is None:
                child.terminate()


@contextmanager
def engine(log, weights):
    tier = next((key for key, path in KATAGO_NETWORKS.items() if path == weights), None)
    if tier is None or not installed((tier,)):
        raise RuntimeError("KataGo files are missing or damaged.")
    with log.open("w", encoding="utf-8") as errors:
        child = subprocess.Popen(
            [str(ENGINE / "katago.exe"), "gtp", "-config", os.devnull, "-override-config", SETTINGS,
             "-model", str(weights)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=errors, text=True, encoding="utf-8", cwd=ENGINE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        with _lock:
            _sessions.add(child)

        def command(line):
            child.stdin.write(line + "\n")
            child.stdin.flush()
            response = []
            while True:
                part = child.stdout.readline()
                if not part:
                    raise RuntimeError(f"KataGo exited during {line}; see {log}")
                if not part.strip() and response:
                    break
                if part.strip():
                    response.append(part.strip())
            reply = "\n".join(response)
            if not reply.startswith("="):
                raise RuntimeError(f"GTP {line}: {reply}")
            return reply[1:].strip()
        try:
            command("boardsize 19")
            command("kata-set-rules tromp-taylor")
            command("komi 7.5")
            yield command
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait()
            with _lock:
                _sessions.discard(child)
            child.stdin.close()
            child.stdout.close()


def katago_placement(game, command):
    legal = game.legal_moves()
    color = game.to_move
    answer = command(f"kata-search_analyze {color} interval 100000 allow {color} {','.join(legal)} 1")
    line = answer.splitlines()[-1]
    if not line.startswith("play ") or line[5:].upper() not in legal:
        raise RuntimeError(f"KataGo did not select a legal board placement: {line}")
    move = line[5:].upper()
    command(f"play {color} {move}")
    return move

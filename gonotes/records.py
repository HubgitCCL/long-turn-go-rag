"""Read the study's game.json and single-variation game.sgf exports."""

import json
import math
from pathlib import Path
import re

from .rules import Game


_ROOT = re.compile(r"\(;((?:[A-Z]+\[[^\]\\]*\])+)")
_NODE = re.compile(r";([BW])\[([a-s])([a-s])\](?:XNOTE\[((?:\\.|[^\]\\])*)\])?(?:XREF\[([^\]\\]+)\])?")
_HEADERS = set("GM FF CA US SZ KM RU PB PW RE XMODE XTIER XNET XNOPASS XEND XREFNET".split())
_POINT = re.compile(r"[A-HJ-T](?:[1-9]|1[0-9])")


def _sgf(text, game):
    root = _ROOT.match(text)
    if not root or not text.endswith(")"):
        raise ValueError("Expected a single study SGF.")
    pairs = re.findall(r"([A-Z]+)\[([^\]]*)\]", root[1])
    header = dict(pairs)
    if len(header) != len(pairs) or not header.keys() <= _HEADERS or header["GM"] != "1":
        raise ValueError("Unsupported SGF properties.")
    moves, notes, readings = [], [], []
    pos = root.end()
    while pos < len(text) - 1:
        match = _NODE.match(text, pos)
        if not match or len(moves) >= 50:
            raise ValueError("Expected up to 50 placements without branches or passes.")
        color, x, y, note, odds = match.groups()
        moves.append((color, game.name((ord(y)-97)*19 + ord(x)-97)))
        pos = match.end()
        if note:
            entry = json.loads(re.sub(r"\\(.)", r"\1", note))
            if entry["ply"] != len(moves):
                raise ValueError("Note attached to the wrong move.")
            notes.append(entry)
        if odds:
            black, white, lead = map(float, odds.split())
            readings.append(dict(ply=len(moves), black_win=black, white_win=white, white_lead=lead))
    return dict(board_size=int(header["SZ"]), komi=float(header["KM"]), rules=header["RU"].lower(),
                B=header["PB"], W=header["PW"], allow_pass=header.get("XNOPASS") != "1",
                condition=header["XMODE"], katago_tier=header["XTIER"], moves=moves,
                notes=notes, referee_evaluations=readings)


def _validate(record, game):
    policy, tier = record["condition"], record["katago_tier"]
    if (record["board_size"] != 19 or record.get("komi", 7.5) != 7.5
            or record.get("rules", "tromp-taylor") != "tromp-taylor"
            or record["B"] != "deepseek-flash" or record["W"] != "KataGo"
            or record["allow_pass"] is not False or policy not in ("direct", "note", "rag")
            or tier not in ("Very weak", "Weak", "Medium", "Strong")):
        raise ValueError("Expected a 19×19 DeepSeek Black vs KataGo White study record.")
    moves = record["moves"]
    if not isinstance(moves, list) or len(moves) > 50:
        raise ValueError("Study records contain at most 50 moves.")
    for color, point in moves:
        if color != game.to_move or not _POINT.fullmatch(point) or not game.is_legal(point):
            raise ValueError("Invalid study move sequence.")
        game.play(point)

    # Rebuild even nested objects so unrelated fields never reach the replay UI.
    notes = []
    expected = range(1, len(moves)+1, 2) if policy != "direct" else range(0)
    entries = record.get("notes", [])
    if not isinstance(entries, list) or len(entries) != len(expected):
        raise ValueError("The notes do not match the prompt condition.")
    for ply, entry in zip(expected, entries):
        anchor, note = entry.get("anchor"), entry["note"]
        retrieval = entry["retrieval"]
        source, reason = retrieval["source_ply"], retrieval["reason"]
        if (entry["ply"] != ply or entry["color"] != "B" or entry["move"] != moves[ply-1][1]
                or not isinstance(note, str) or not 1 <= len(note) <= 480
                or not isinstance(reason, str) or len(reason) > 512
                or (anchor not in (None, "") and not _POINT.fullmatch(anchor))
                or (ply == 1 and source is not None)
                or (ply > 1 and (type(source) is not int or source not in range(1, ply, 2)))
                or (policy == "note" and ply > 1 and source != ply-2)):
            raise ValueError("Invalid note or retrieval source.")
        notes.append(dict(ply=ply, color="B", move=entry["move"], anchor=anchor, note=note,
                          retrieval=dict(source_ply=source, reason=reason)))

    readings = []
    for entry in record.get("referee_evaluations", []):
        ply = entry["ply"]
        values = {k: entry[k] for k in ("black_win", "white_win", "white_lead")}
        if (type(ply) is not int or not 1 <= ply <= len(moves) or (readings and ply <= readings[-1]["ply"])
                or not all(type(v) in (float, int) and math.isfinite(v) for v in values.values())
                or not 0 <= values["black_win"] <= 1 or not 0 <= values["white_win"] <= 1):
            raise ValueError("Invalid referee reading.")
        readings.append(dict(ply=ply, **values))
    return dict(moves=game.moves, condition=policy, katago_tier=tier, notes=notes,
                referee_evaluations=readings)


def read_record(path):
    """Return only validated moves, prompt condition, opponent tier, notes and estimates."""
    path = Path(path)
    if path.suffix.lower() not in (".json", ".sgf") or path.stat().st_size > 2_000_000:
        raise ValueError("Choose a study game.json or game.sgf file.")
    text = path.read_text(encoding="utf-8-sig").strip()
    game = Game(19, 7.5, allow_pass=False)
    try:
        data = _sgf(text, game) if path.suffix.lower() == ".sgf" else json.loads(text)
        return _validate(data, game)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError("Malformed study record.") from exc

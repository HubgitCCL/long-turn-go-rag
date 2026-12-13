"""Read the study's game.json and single-variation game.sgf exports."""

import json
import math
from pathlib import Path
import re

from .engine import KATAGO_NETWORKS, RATINGS
from .rules import Game, result_text


_ROOT = re.compile(r"\(;((?:[A-Z]+\[[^\]\\]*\])+)")
_NODE = re.compile(r";([BW])\[([a-s])([a-s])\](?:XNOTE\[((?:\\.|[^\]\\])*)\])?(?:XREF\[([^\]\\]+)\])?")
_HEADERS = set("GM FF CA US SZ KM RU PB PW RE XMODE XTIER XNET XNOPASS XEND XREFNET "
               "XLIMIT XBTIER XBNET XWELO XBELO XELOPOOL".split())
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
        if not match:
            raise ValueError("Expected a single sequence of placements without branches or passes.")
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
    record = dict(board_size=int(header["SZ"]), komi=float(header["KM"]), rules=header["RU"].lower(),
                  B=header["PB"], W=header["PW"], allow_pass=header.get("XNOPASS") != "1",
                  condition=header["XMODE"], katago_tier=header["XTIER"], black_tier=header.get("XBTIER"),
                  moves=moves, notes=notes, referee_evaluations=readings)
    for tag, key in (("XNET", "network"), ("XBNET", "black_network"), ("XELOPOOL", "elo_pool"),
                     ("XWELO", "katago_elo"), ("XBELO", "black_elo")):
        if tag in header:
            record[key] = float(header[tag]) if key.endswith("_elo") else header[tag]
    if "XLIMIT" in header:
        limit = header["XLIMIT"]
        if limit != "none" and not re.fullmatch("[0-9]+", limit):
            raise ValueError("Invalid SGF move limit.")
        record["move_limit"] = None if limit == "none" else int(limit)
    if header.get("XEND") == "no_legal_placement":
        record.update(status="complete", end_reason="no_legal_placement", result=header.get("RE"))
    return record


def _validate(record, game):
    policy, tier = record["condition"], record["katago_tier"]
    selfplay = policy == "selfplay"
    black_tier = record.get("black_tier") if selfplay else None
    if (record["board_size"] != 19 or record.get("komi", 7.5) != 7.5
            or record.get("rules", "tromp-taylor") != "tromp-taylor"
            or record["B"] != ("KataGo" if selfplay else "deepseek-flash") or record["W"] != "KataGo"
            or record["allow_pass"] is not False or policy not in ("direct", "note", "rag", "selfplay")
            or tier not in KATAGO_NETWORKS or (selfplay and black_tier not in KATAGO_NETWORKS)):
        raise ValueError("Expected a 19×19 DeepSeek vs KataGo or KataGo self-play record.")
    # Older exports predate the Elo picker and may have only tier names.
    rated = any(field in record for field in ("elo_pool", "katago_elo", "black_elo"))
    if rated and record.get("elo_pool") != "kata1":
        raise ValueError("Expected a kata1 reference rating.")
    players = [(tier, "network", "katago_elo")]
    if selfplay:
        players.append((black_tier, "black_network", "black_elo"))
    elif "black_elo" in record or "black_network" in record:
        raise ValueError("DeepSeek has no KataGo network or reference rating.")
    for level, network, elo in players:
        if (rated or network in record) and record.get(network) != KATAGO_NETWORKS[level].name:
            raise ValueError("The network does not match the KataGo tier.")
        if rated and record.get(elo) != RATINGS[level]:
            raise ValueError("The reference Elo does not match the KataGo network.")
    moves = record["moves"]
    if not isinstance(moves, list):
        raise ValueError("Expected a list of moves.")
    # Legacy exports had a fixed checkpoint and did not always record it.
    limit = record.get("move_limit", 50 if len(moves) <= 50 else None)
    if limit is not None and (type(limit) is not int or limit < 1 or len(moves) > limit):
        raise ValueError("Invalid move limit or too many moves for the recorded limit.")
    for color, point in moves:
        if color != game.to_move or not _POINT.fullmatch(point) or not game.is_legal(point):
            raise ValueError("Invalid study move sequence.")
        game.play(point)

    result = None
    if record.get("end_reason") == "no_legal_placement":
        if record.get("status") != "complete" or not game.over:
            raise ValueError("The game still has legal placements or is incomplete.")
        result = result_text(game.score())
        if record.get("result") != result:
            raise ValueError("The result disagrees with the final board.")

    # Rebuild even nested objects so unrelated fields never reach the replay UI.
    notes = []
    expected = range(1, len(moves)+1, 2) if policy in ("note", "rag") else range(0)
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
    return dict(moves=game.moves, condition=policy, katago_tier=tier, black_tier=black_tier,
                move_limit=limit, result=result, notes=notes, referee_evaluations=readings)


def read_record(path):
    """Read a replay, retaining only game settings, moves, notes, estimates and a verified score."""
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

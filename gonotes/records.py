"""Read the study's game.json and single-variation game.sgf exports."""

import json
import math
from pathlib import Path
import re
from string import Template

from .engine import KATAGO_NETWORKS, RATINGS
from .experiment import MODEL, check_resignation, matchup, player_settings, resign_settings
from .rules import Game, result_text


_ROOT = re.compile(r"\(;((?:[A-Z]+\[[^\]\\]*\])+)")
_NODE = re.compile(r";([BW])\[([a-s])([a-s])\](?:XNOTE\[((?:\\.|[^\]\\])*)\])?(?:XREF\[([^\]\\]+)\])?")
_HEADERS = set("GM FF CA US SZ KM RU PB PW RE XMODE XTIER XNET XNOPASS XEND XREFNET XREFTIER XRESIGN "
               "XLIMIT XBTIER XBNET XWELO XBELO XELOPOOL XWTIER XWNET XBPOLICY XWPOLICY".split())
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
                  moves=moves, notes=notes, referee_evaluations=readings)
    if "XELOPOOL" in header:
        record["elo_pool"] = header["XELOPOOL"]
    if "XTIER" in header:
        if {"XWTIER", "XWNET", "XBPOLICY", "XWPOLICY"}.intersection(header):
            raise ValueError("Mixed legacy and per-player settings.")
        record.update(condition=header["XMODE"], katago_tier=header["XTIER"], black_tier=header.get("XBTIER"))
        for tag, field in (("XNET", "network"), ("XBNET", "black_network"),
                           ("XWELO", "katago_elo"), ("XBELO", "black_elo")):
            if tag in header:
                record[field] = float(header[tag]) if field.endswith("_elo") else header[tag]
    else:
        if "XNET" in header:
            raise ValueError("Unexpected legacy network setting.")
        record.update(matchup=header["XMODE"], players={})
        for color in ("B", "W"):
            player = dict(type="katago" if record[color] == "KataGo" else "deepseek")
            for field in ("tier", "net", "elo", "policy"):
                tag = f"X{color}{field.upper()}"
                if tag in header:
                    player["network" if field == "net" else field] = (
                        float(header[tag]) if field == "elo" else header[tag])
            record["players"][color] = player
    if "XLIMIT" in header:
        limit = header["XLIMIT"]
        if limit != "none" and not re.fullmatch("[0-9]+", limit):
            raise ValueError("Invalid SGF move limit.")
        record["move_limit"] = None if limit == "none" else int(limit)
    if "XREFNET" in header:
        record["referee_network"] = header["XREFNET"]
    if "XREFTIER" in header:
        record["referee_tier"] = header["XREFTIER"]
    if "XRESIGN" in header:
        first, interval, count, winrate, lead = header["XRESIGN"].split()
        record["auto_resign"] = dict(first_ply=int(first), interval=int(interval), consecutive=int(count),
                                     winrate=float(winrate), lead=float(lead))
    end = header.get("XEND")
    # Original SGFs did not store the thresholds. Replay their moves without
    # presenting an unverified automatic result as an adjudicated win.
    if end == "auto_resign" and "XTIER" in header and "XRESIGN" not in header:
        return record
    if end == "move_limit":
        record.setdefault("move_limit", len(moves))
    record.update(status="complete" if end in ("auto_resign", "no_legal_placement") else None,
                  end_reason=end, result=header.get("RE"))
    return record


def _legacy_players(record):
    """The original exports fixed White to KataGo and stored settings at the root."""
    players = {"W": dict(type="katago", tier=record["katago_tier"])}
    if record["condition"] == "selfplay":
        players["B"] = dict(type="katago", tier=record["black_tier"])
    else:
        players["B"] = dict(type="deepseek", policy=record["condition"])
    for color, network, elo in (("W", "network", "katago_elo"), ("B", "black_network", "black_elo")):
        if network in record:
            players[color]["network"] = record[network]
        if elo in record:
            players[color]["elo"] = record[elo]
    return players


def _players(record):
    legacy = "players" not in record
    raw = _legacy_players(record) if legacy else record["players"]
    players = player_settings(raw)
    if not legacy and record["matchup"] != matchup(players):
        raise ValueError("The matchup disagrees with the player settings.")
    # Early exports predate the Elo picker and may have only tier names.
    rated = not legacy or "elo_pool" in record or any("elo" in p for p in raw.values())
    has_network = any(p["type"] == "katago" for p in players.values())
    if rated and record.get("elo_pool") != ("kata1" if has_network else None):
        raise ValueError("Unexpected rating pool.")
    for color, player in players.items():
        katago = player["type"] == "katago"
        if record[color] != ("KataGo" if katago else MODEL):
            raise ValueError("The player name disagrees with the settings.")
        if katago:
            tier, data = player["tier"], raw[color]
            if (rated or "network" in data) and data.get("network") != KATAGO_NETWORKS[tier].name:
                raise ValueError("The network does not match the KataGo tier.")
            if rated and data.get("elo") != RATINGS[tier]:
                raise ValueError("The reference Elo does not match the KataGo network.")
    return players


def _templates(record, players):
    """Recover only recognized prompt templates. SGF and early JSON may omit them."""
    templates = {}
    fields = {"size", "komi", "turn", "board", "moves", "legal", "output"}
    for color, player in players.items():
        if player["type"] != "deepseek":
            continue
        source = record["players"][color] if "players" in record else record
        text = source.get("prompt_template")
        if isinstance(text, str) and text.strip():
            template = Template(text)
            if template.is_valid() and fields.issuperset(template.get_identifiers()):
                templates[color] = text
    return templates


def _outcome(record, game, limit, readings):
    """Recompute the scheduled checks before accepting a referee decision."""
    tier = record.get("referee_tier", "Strong")
    raw = record.get("auto_resign")
    policy = resign_settings(raw)
    if tier not in KATAGO_NETWORKS:
        raise ValueError("Unknown KataGo referee.")
    expected = KATAGO_NETWORKS[tier].name
    if (("referee_tier" in record or "referee_network" in record) and record.get("referee_network") != expected
            or policy and raw.get("network", expected) != expected):
        raise ValueError("The referee network does not match its tier.")

    final = len(game.moves)
    end = record.get("end_reason")
    result, checks, winner = None, [], None
    if policy:
        # Checkpoints and a natural finish take precedence over a referee check.
        last = final - int(final == limit or game.over)
        by_ply = {r["ply"]: r for r in readings}
        for ply in range(policy["first_ply"], last + 1, policy["interval"]):
            if ply not in by_ply:
                if ply == final and not end:  # Interrupted while evaluating the last move.
                    break
                raise ValueError("Missing a scheduled referee reading.")
            winner = check_resignation(by_ply[ply], policy, checks)
            if winner and ply != final:
                raise ValueError("The game continued after a referee decision.")
    if record.get("resignation_checks", checks) != checks:
        raise ValueError("The recorded checks disagree with the referee readings.")
    if end == "auto_resign":
        if record.get("status") != "complete" or not winner:
            raise ValueError("The referee readings do not support an early win.")
        result = winner + "+R"
    elif winner:
        raise ValueError("Missing the referee decision.")
    elif end == "no_legal_placement":
        if record.get("status") != "complete" or not game.over:
            raise ValueError("The game still has legal placements or is incomplete.")
        result = result_text(game.score())
    elif end == "move_limit":
        if final != limit:
            raise ValueError("The game did not reach its move limit.")
    else:
        end = None
    if record.get("result") != result and (end or "players" in record):
        raise ValueError("The result disagrees with the recorded ending.")
    return dict(referee_tier=tier, auto_resign=policy, resignation_checks=checks,
                end_reason=end, result=result)


def _validate(record, game):
    if (record["board_size"] != 19 or record.get("komi", 7.5) != 7.5
            or record.get("rules", "tromp-taylor") != "tromp-taylor"
            or record["allow_pass"] is not False):
        raise ValueError("Expected a 19×19 Go Notes study record.")
    players = _players(record)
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

    # Rebuild even nested objects so unrelated fields never reach the replay UI.
    notes = []
    expected = [(ply, color) for ply, (color, _) in enumerate(moves, 1)
                if players[color].get("policy") in ("note", "rag")]
    entries = record.get("notes", [])
    if not isinstance(entries, list) or len(entries) != len(expected):
        raise ValueError("The notes do not match the prompt condition.")
    for (ply, color), entry in zip(expected, entries):
        policy = players[color]["policy"]
        anchor, note = entry.get("anchor"), entry["note"]
        retrieval = entry["retrieval"]
        source, reason = retrieval["source_ply"], retrieval["reason"]
        if (entry["ply"] != ply or entry["color"] != color or entry["move"] != moves[ply-1][1]
                or not isinstance(note, str) or not 1 <= len(note) <= 480
                or not isinstance(reason, str) or len(reason) > 512
                or (anchor not in (None, "") and not _POINT.fullmatch(anchor))
                or (ply <= 2 and source is not None)
                or (ply > 2 and (type(source) is not int or source not in range(ply-2, 0, -2)))
                or (policy == "note" and ply > 2 and source != ply-2)):
            raise ValueError("Invalid note or retrieval source.")
        notes.append(dict(ply=ply, color=color, move=entry["move"], anchor=anchor, note=note,
                          retrieval=dict(source_ply=source, reason=reason)))

    readings = []
    timeline = record.get("referee_evaluations", [])
    # Legacy runs could enable scheduled checks without a per-move evaluator.
    if not timeline and "players" not in record and record.get("auto_resign"):
        timeline = record.get("resignation_checks", [])
    for entry in timeline:
        ply = entry["ply"]
        values = {k: entry[k] for k in ("black_win", "white_win", "white_lead")}
        if (type(ply) is not int or not 1 <= ply <= len(moves) or (readings and ply <= readings[-1]["ply"])
                or not all(type(v) in (float, int) and math.isfinite(v) for v in values.values())
                or not 0 <= values["black_win"] <= 1 or not 0 <= values["white_win"] <= 1):
            raise ValueError("Invalid referee reading.")
        readings.append(dict(ply=ply, **values))
    return dict(moves=game.moves, players=players, templates=_templates(record, players),
                move_limit=limit, notes=notes, referee_evaluations=readings,
                **_outcome(record, game, limit, readings))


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
